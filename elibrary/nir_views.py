from collections import Counter
from datetime import date
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from io import BytesIO

from . import deepseek
from .categories import NIR_CATEGORIES
from .excel_import import import_xlsx
from .introduction import IntroductionForm, default_settings, generate_introduction
from .models import CheckJob, NirApiSettings, NirEntry, NirIntroduction, Teacher
from .nir import make_nir_docx, report_data
from .nir_doi import DOI_JOB


NIR_TABS = {"all": "Все записи", **NIR_CATEGORIES, "students": "Студенты и их работы", "staff": "Кадровый потенциал"}
PROPOSAL_SALT = "nir-description-v1"
IMPORT_TITLES = {"all": "Загрузить Excel", "teachers": "Загрузить преподавателей",
                 "students": "Загрузить студентов", "works": "Загрузить работы НИР"}


def report_filters(request):
    params = request.GET if request.method == "GET" else request.POST
    try:
        year = int(params.get("year", date.today().year))
    except (TypeError, ValueError) as exc:
        raise Http404 from exc
    author = params.get("author", "")
    tab = params.get("tab", "all")
    if not 1900 <= year <= 2100 or tab not in NIR_TABS:
        raise Http404
    if author and not Teacher.objects.filter(pk=author).exists():
        raise Http404
    return year, author, tab


def nir_url(year, author="", tab="all"):
    return reverse("nir") + "?" + urlencode({"year": year, "author": author, "tab": tab})


def introduction_lines(owner, year, author):
    return NirIntroduction.objects.filter(owner=owner, year=year, author=author).values_list("lines", flat=True).first() or []


def intro_form(owner):
    saved = NirApiSettings.objects.filter(owner=owner).values("endpoint", "model").first()
    return IntroductionForm(initial=saved or default_settings())


@login_required
@require_GET
def nir_page(request):
    year, author, tab = report_filters(request)
    data = report_data(request.user, year, author)
    rows = data["rows"]
    if tab == "students":
        rows = [row for row in rows if row["students"]]
    elif tab == "staff":
        rows = []
    elif tab != "all":
        rows = [row for row in rows if row["category"] == tab]
    analysis = request.session.pop("nir_analysis", None)
    return render(request, "nir.html", {
        **data, "active_area": "nir", "author_id": author, "tab": tab,
        "tabs": NIR_TABS.items(), "visible_rows": rows, "ai_ready": bool(deepseek.api_key()),
        "analysis": analysis,
        "introduction_form": intro_form(request.user),
        "introduction": introduction_lines(request.user, year, author),
    })


@login_required
@require_GET
def nir_download(request):
    year, author, _ = report_filters(request)
    data = report_data(request.user, year, author)
    data["introduction"] = introduction_lines(request.user, year, author)
    return FileResponse(BytesIO(make_nir_docx(data)), as_attachment=True, filename=f"NIR-{year}.docx")


@login_required
@require_POST
def nir_find_doi(request):
    year, author, tab = report_filters(request)
    if not report_data(request.user, year, author)["doi_pending"]:
        return redirect(nir_url(year, author, tab))
    job = CheckJob.objects.filter(
        owner=request.user, state__in=["queued", "running"], parameters__kind=DOI_JOB,
        parameters__year=year, parameters__author=author,
    ).first()
    if job is None:
        job = CheckJob.objects.create(
            owner=request.user, request_key=uuid.uuid4(),
            parameters={"kind": DOI_JOB, "year": year, "author": author, "tab": tab},
            stage="Ожидает запуска поиска DOI",
        )
    return redirect("nir_doi_progress", pk=job.pk)


@login_required
@require_GET
def nir_doi_progress(request, pk):
    job = get_object_or_404(CheckJob, pk=pk, owner=request.user, parameters__kind=DOI_JOB)
    parameters = job.parameters
    return render(request, "nir_doi.html", {
        "active_area": "nir", "job": job, "year": parameters["year"],
        "finished": job.state not in {"queued", "running"},
        "report_url": nir_url(parameters["year"], parameters["author"], parameters["tab"]),
    })


@login_required
@require_POST
def nir_introduction(request):
    year, author, tab = report_filters(request)
    back = nir_url(year, author, tab) + "#introduction"
    form = IntroductionForm(request.POST)
    if not form.is_valid():
        for field_errors in form.errors.values():
            for error in field_errors:
                messages.error(request, error)
        return redirect(back)
    values = form.cleaned_data
    options = {"endpoint": values["endpoint"], "model": values["model"]}
    NirApiSettings.objects.update_or_create(owner=request.user, defaults=options)
    if request.POST.get("action") == "save":
        messages.success(request, "Адрес API и модель сохранены.")
        return redirect(back)

    data = report_data(request.user, year, author)
    summary = {
        "год": year,
        "охват": "выбранный преподаватель" if author else "кафедра",
        "количество записей по разделам": dict(Counter(row["category_label"] for row in data["rows"])),
        "записей всего": len(data["rows"]),
        "преподавателей в выборке": len(data["selected"]),
    }
    try:
        lines = generate_introduction(**options, key=values["key"], summary=summary)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        NirIntroduction.objects.update_or_create(
            owner=request.user, year=year, author=author, defaults={"lines": lines},
        )
        messages.success(request, "Введение готово и добавлено в отчёт Word.")
    return redirect(back)


@login_required
@require_http_methods(["GET", "POST"])
def excel_upload(request, kind="all"):
    return_to = request.POST.get("return_to") if request.method == "POST" else request.GET.get("return_to")
    area = "nir" if return_to == "nir" else "search"
    context = {"kind": kind, "title": IMPORT_TITLES[kind], "work_types": NIR_CATEGORIES.values(),
               "return_to": return_to or "", "active_area": area}
    if request.method == "POST":
        file = request.FILES.get("xlsx")
        try:
            year = date.today().year if kind == "teachers" else int(request.POST.get("year", ""))
            if not 1900 <= year <= 2100:
                raise ValueError("Проверьте год отчёта.")
            if not file or not file.name.lower().endswith(".xlsx") or file.size > 8 * 1024 * 1024:
                raise ValueError("Выберите таблицу Excel .xlsx размером до 8 МБ.")
            staff, students, entries = import_xlsx(request.user, file.read(), year, kind=kind)
        except ValueError as exc:
            return render(request, "excel.html", {**context, "year": request.POST.get("year"), "error": str(exc)}, status=400)
        counts = {"teachers": f"Преподавателей загружено — {staff}.", "students": f"Студентов загружено — {students}.",
                  "works": f"Работ загружено — {entries}."}
        messages.success(request, counts.get(kind, f"Загружено из Excel — преподаватели: {staff}, студенты: {students}, работы: {entries}."))
        if return_to != "nir":
            return redirect("home")
        if kind == "teachers":
            submitted_year = request.POST.get("report_year", "")
            if len(submitted_year) == 4 and submitted_year.isascii() and submitted_year.isdecimal():
                requested_year = int(submitted_year)
                if 1900 <= requested_year <= 2100:
                    year = requested_year
        return redirect(nir_url(year, tab={"teachers": "staff", "students": "students"}.get(kind, "all")))
    return render(request, "excel.html", {**context, "year": request.GET.get("year", date.today().year)})


@login_required
@require_POST
def nir_analyze(request):
    year, author, tab = report_filters(request)
    entry_id = request.POST.get("entry", "")
    entry = None
    if entry_id:
        if not entry_id.isdecimal():
            raise Http404
        entry = get_object_or_404(NirEntry, pk=entry_id, owner=request.user, year=year)
        payload = {
            "year": year, "category": NIR_CATEGORIES[entry.category],
            "title": entry.title, "description": entry.description,
        }
    else:
        data = report_data(request.user, year, author)
        payload = {
            "year": year, "staff": len(data["selected"]), "staff_with_saved_search": data["scanned"],
            "staff_with_partial_or_legacy_search": data["incomplete"],
            "student_roster_count": data["student_count"], "excluded_unconfirmed": data["excluded"],
            "categories": dict(Counter(row["category_label"] for row in data["rows"])),
            "records_with_unknown_participants": sum(bool(row["unmatched"]) for row in data["rows"]),
        }
    try:
        result = deepseek.ask(payload, entry=entry is not None)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        proposal = ""
        if entry and not entry.description and result["description"]:
            proposal = signing.dumps(
                {"id": entry.pk, "owner": request.user.pk, "year": year, "title": entry.title, "description": result["description"]},
                salt=PROPOSAL_SALT,
            )
        request.session["nir_analysis"] = {"text": result["analysis"], "suggestion": result["description"] if proposal else "",
                                           "proposal": proposal, "title": entry.title if entry else ""}
    return redirect(nir_url(year, author, tab) + ("#deepseek" if "nir_analysis" in request.session else ""))


@login_required
@require_POST
def nir_apply(request):
    year, author, tab = report_filters(request)
    try:
        data = signing.loads(request.POST.get("proposal", ""), salt=PROPOSAL_SALT, max_age=900)
    except signing.BadSignature:
        messages.error(request, "Предложение устарело. Запросите анализ ещё раз.")
        return redirect(nir_url(year, author, tab))
    if data["owner"] != request.user.pk or data["year"] != year:
        raise Http404
    updated = NirEntry.objects.filter(pk=data["id"], owner=request.user, year=year, title=data["title"], description="").update(
        description=data["description"],
    )
    if updated:
        messages.success(request, "Описание сохранено в базе НИР.")
    else:
        messages.error(request, "Запись уже изменена. Откройте её снова.")
    return redirect(nir_url(year, author, tab))

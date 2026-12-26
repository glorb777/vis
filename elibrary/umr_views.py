from datetime import date
import re

import httpx
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .models import UmrWorkspace
from .umr import blocks, export
from .umr_data import CODES, URL, helios, science, supplement


def default_period():
    today = timezone.localdate()
    year = today.year if today.month >= 7 else today.year-1
    return f"{year-1}-09-01/{year}-06-30"


def period(post):
    try:
        start, end = (date.fromisoformat(post.get(k, "")) for k in ("start", "end"))
    except ValueError:
        raise ValueError("Укажите обе даты отчёта.") from None
    if start > end:
        raise ValueError("Начало периода должно быть не позднее его окончания.")
    return f"{start}/{end}"


def save_draft(request, ws, previous, sections):
    post = request.POST
    draft = ws.periods.setdefault(previous, {})
    chosen = set(post.getlist("include"))
    selection = draft.setdefault("selection", {})
    codes = draft.setdefault("codes", {})
    for section in sections:
        n = str(section["number"])
        name = "note_"+n
        if name in post:
            value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", post[name]).strip()
            if len(value)>20000:
                raise ValueError("В каждом разделе допускается до 20 000 символов.")
            draft.setdefault("notes", {})[n] = value
        if "remove_"+n in post:
            draft.setdefault("extras", {}).pop(n, None)
        targets = {n}
        for part in section["parts"]:
            if part["title"]:
                key = part["key"]
                targets.add(key)
                if "subnote_"+key in post:
                    note = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", post["subnote_"+key]).strip()
                    if len(note)>20000:
                        raise ValueError("В каждом подпункте допускается до 20 000 символов.")
                    draft.setdefault("subnotes", {})[key] = note
                if "remove_"+key in post:
                    draft.setdefault("extras", {}).pop(key, None)
        target = post.get("target_"+n, n)
        if target not in targets:
            raise ValueError("Выберите подпункт для таблицы.")
        draft.setdefault("targets", {})[n] = target
        if "extra_"+n in request.FILES:
            try:
                draft.setdefault("extras", {})[target] = supplement(request.FILES["extra_"+n])
            except ValueError as exc:
                raise ValueError(f"Раздел {n}. {exc}") from exc
        for part in section["parts"]:
            for row in part["rows"]:
                key = row["id"]
                if "has_rows" in post:
                    selection[key] = key in chosen
                if "code_"+key in post:
                    code = post["code_"+key]
                    codes[key] = code if code in CODES else ""


@login_required
@require_http_methods(["GET", "POST"])
def umr(request):
    ws, _ = UmrWorkspace.objects.get_or_create(owner=request.user)
    previous = ws.active_period or default_period()
    start, end = previous.split("/")
    site = helios()
    sections = blocks(ws.records, site["rows"], start, end, ws.periods.get(previous, {}))
    if request.method=="POST":
        action = request.POST.get("action", "apply")
        try:
            if request.POST.get("revision") != str(ws.revision):
                raise ValueError("Черновик уже изменён в другой вкладке. Обновите страницу перед сохранением.")
            target = period(request.POST)
            if target!=previous and (action!="apply" or any(k.startswith("extra_") for k in request.FILES)):
                raise ValueError("Сначала примените новый период, затем дополните разделы или скачайте отчёт.")
            uploads = request.FILES.getlist("science")
            if len(uploads)>5:
                raise ValueError("Выберите до пяти книг одновременно.")
            if sum(f.size for _, files in request.FILES.lists() for f in files) > 30*1024*1024:
                raise ValueError("Загрузите не более 30 МБ за один раз.")
            save_draft(request, ws, previous, sections)
            if uploads:
                unique = {}
                for upload in uploads:
                    for row in science(upload):
                        unique.setdefault(row["id"], row)
                if len(unique)>3500:
                    raise ValueError("Слишком много записей. Загрузите до 3500 уникальных строк.")
                ws.records = list(unique.values())
                ws.files = [f.name for f in uploads]
            if action=="refresh":
                site = helios(refresh=True)
            ws.active_period = target
            updated = UmrWorkspace.objects.filter(pk=ws.pk, revision=ws.revision).update(
                files=ws.files, records=ws.records, periods=ws.periods, active_period=target, revision=ws.revision+1)
            if not updated:
                raise ValueError("Черновик уже изменился. Обновите страницу.")
            if action=="download":
                sections = blocks(ws.records, site["rows"], start, end, ws.periods.get(target, {}))
                response = HttpResponse(export(sections, start, end),
                    content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
                response["Content-Disposition"] = f'attachment; filename="UMR_{start}_{end}.docx"'
                response["X-UMR-Revision"] = str(ws.revision+1)
                return response
            if uploads:
                messages.success(request, f"Загружено книг — {len(uploads)}. Уникальных записей за все годы — {len(ws.records)}.")
            elif action=="refresh":
                messages.success(request, "Сведения ПГНИУ обновлены.")
            else:
                messages.success(request, "Черновик сохранён. Показаны данные за выбранный период.")
            return redirect("umr")
        except (ValueError, OSError, httpx.HTTPError) as exc:
            error = str(exc) if isinstance(exc, ValueError) else "Не удалось обновить ПГНИУ. Сохранённые сведения доступны."
            messages.error(request, error)
            ws.refresh_from_db()
            for section in sections:
                n = str(section["number"])
                section["text"] = request.POST.get("note_"+n, section["text"])
                section["target"] = request.POST.get("target_"+n, section["target"])
                for part in section["parts"]:
                    part["note"] = request.POST.get("subnote_"+part["key"], part["note"])
                    for row in part["rows"]:
                        row["checked"] = row["id"] in request.POST.getlist("include")
                        row["code"] = request.POST.get("code_"+row["id"], row["code"])
    return render(request, "umr.html", dict(active_area="umr", sections=sections, start=start,
        end=end, files=ws.files, revision=ws.revision, site_date=site["date"], url=URL, codes=CODES))

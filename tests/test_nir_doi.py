from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.utils import timezone
from docx import Document

from elibrary.doi import lookup_doi
from elibrary.models import AuthorCache, CheckJob, NirDoiMatch, NirEntry, Teacher


def test_wrong_year_and_author_are_rejected_before_datacite_fallback():
    title = "Исследование конкурентоспособности в регионе"

    def handle(request):
        if request.url.host == "api.crossref.org":
            return httpx.Response(200, json={"message": {"items": [
                {"DOI": "10.1234/another-year", "title": [title], "type": "journal-article",
                 "published": {"date-parts": [[2023]]}, "author": [{"family": "Иванов", "given": "Иван"}]},
                {"DOI": "10.1234/another-author", "title": [title], "type": "journal-article",
                 "published": {"date-parts": [[2024]]}, "author": [{"family": "Иванов", "given": "Игорь"}]},
            ]}})
        assert request.url.host == "api.datacite.org"
        return httpx.Response(200, json={"data": [{"id": "10.1234/correct", "attributes": {
            "publicationYear": 2024, "titles": [{"title": title}], "types": {"resourceTypeGeneral": "JournalArticle"},
            "creators": [{"familyName": "Иванов", "givenName": "Иван"}],
        }}]})

    with httpx.Client(transport=httpx.MockTransport(handle)) as api:
        assert lookup_doi(api, title, 2024, ["Иванов Иван Иванович"], "journal_article") == ("10.1234/correct", "DataCite")


def test_ambiguous_registry_matches_are_left_empty():
    title = "Экономический рост регионов"
    record = {"title": [title], "type": "journal-article", "issued": {"date-parts": [[2024]]},
              "author": [{"family": "Иванов", "given": "Иван"}]}

    def handle(request):
        assert request.url.host == "api.crossref.org"
        items = [{**record, "DOI": "10.1234/first"}, {**record, "DOI": "10.1234/second"}]
        return httpx.Response(200, json={"message": {"items": items}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as api:
        assert lookup_doi(api, title, 2024, ["Иванов Иван Иванович"], "journal_article") == ("", "")


@pytest.mark.django_db
def test_nir_doi_uses_card_and_registry_and_writes_missing_in_word(client, settings):
    year = date.today().year
    owner = get_user_model().objects.create_user(username="report-with-doi")
    client.force_login(owner)
    name = "Иванов Иван Иванович"
    teacher = Teacher.objects.create(author_id="42", name=name)
    AuthorCache.objects.create(
        owner=owner, teacher=teacher, start_year=year, end_year=year, cached_at=timezone.now(),
        results=[{"id": "101", "year": year, "status": "confirmed", "title": "Публикация eLibrary",
                  "url": "https://elibrary.ru/item.asp?id=101", "publication_type": "journal_article"}],
        articles={"101": {"doi": "https://doi.org/10.1234/card"}},
    )
    NirEntry.objects.create(owner=owner, year=year, source_key="x", category="journal_article",
                            title="Поиск по реестру", participants=[name])
    NirEntry.objects.create(owner=owner, year=year, source_key="y", category="journal_article",
                            title="Без подтверждённого DOI")

    page = client.get(f"/nir/?year={year}")
    assert "https://doi.org/10.1234/card" in page.content.decode()
    assert "нету" in page.content.decode()
    started = client.post("/nir/doi/", {"year": year})
    assert started.status_code == 302
    job = CheckJob.objects.get()
    assert client.get(started.url).status_code == 200
    with TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
        settings.LOCAL_DIR = Path(folder)
        with patch("elibrary.nir_doi.lookup_doi", return_value=("10.1234/registry", "Crossref")) as lookup:
            call_command("process_jobs", "--once")
    lookup.assert_called_once()
    job.refresh_from_db()
    assert job.state == "completed" and job.processed == 1
    assert NirDoiMatch.objects.get(owner=owner).doi == "10.1234/registry"
    result = client.get(f"/nir/?year={year}")
    assert "https://doi.org/10.1234/registry" in result.content.decode()
    response = client.get(f"/nir/download/?year={year}")
    report = Document(BytesIO(b"".join(response.streaming_content)))
    works = "\n".join(row.cells[1].text for row in report.tables[1].rows)
    assert all(f"DOI: {doi}" in works for doi in ("10.1234/card", "10.1234/registry", "нету"))

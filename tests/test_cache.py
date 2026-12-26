"""Regression tests for author snapshots and nondestructive refreshes."""
from datetime import timedelta
from unittest.mock import patch
import uuid

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from elibrary.cache import get_cache, mark_attempt, record_failure, store_results
from elibrary.models import AuthorCache, CheckJob


pytestmark = pytest.mark.django_db


@pytest.fixture
def owner():
    return get_user_model().objects.create_user(username="cache-owner")


def job_for(owner, *, start_year=2022, end_year=2026, author_id="147923", results=None, complete=True):
    return CheckJob.objects.create(
        owner=owner, request_key=uuid.uuid4(),
        parameters={"author_id": author_id, "author_name": "Иванов Иван Иванович", "start_year": start_year, "end_year": end_year, "source_mode": "live"},
        results=results or [], source_complete=complete,
    )


def row(article_id, *, score=100, status="confirmed"):
    return {"id": str(article_id), "title": f"Статья {article_id}", "score": score, "status": status, "explanation": "Исходное решение"}


def stored(owner, results=None):
    initial = job_for(owner, results=results if results is not None else [row("1")])
    before = timezone.now() - timedelta(days=1)
    with patch("elibrary.cache.timezone.now", return_value=before):
        snapshot = store_results(initial, {"1": {"id": "1", "affiliation": "ПГНИУ"}})
    return snapshot, initial, before


def test_snapshots_are_isolated_by_owner_author_and_exact_period(owner):
    one = get_cache(job_for(owner))
    assert get_cache(job_for(owner)).pk == one.pk
    another_owner = get_user_model().objects.create_user(username="cache-other")
    others = [
        get_cache(job_for(another_owner)),
        get_cache(job_for(owner, start_year=2023)),
        get_cache(job_for(owner, end_year=2025)),
        get_cache(job_for(owner, author_id="77595")),
    ]
    assert all(snapshot.pk != one.pk for snapshot in others)
    assert len({snapshot.pk for snapshot in others}) == 4
    assert AuthorCache.objects.count() == 5


def test_failed_refresh_preserves_results_success_dates_and_source_completeness(owner):
    snapshot, previous_job, before = stored(owner)
    original_results = snapshot.results
    original_articles = snapshot.articles
    failure = job_for(owner, complete=False)
    after = before + timedelta(hours=3)
    with patch("elibrary.cache.timezone.now", return_value=after):
        record_failure(failure, "Источник заблокировал запрос")
    snapshot.refresh_from_db()
    assert snapshot.results == original_results
    assert snapshot.articles == original_articles
    assert snapshot.cached_at == before
    assert snapshot.last_complete_at == before
    assert snapshot.latest_job_id == previous_job.pk
    assert snapshot.source_complete is True
    assert snapshot.last_attempt_at == after
    assert snapshot.last_error == "Источник заблокировал запрос"


def test_partial_refresh_preserves_known_result_instead_of_insufficient(owner):
    snapshot, _, before = stored(owner)
    refresh = job_for(owner, results=[row("1", score=None, status="insufficient"), row("2", score=50, status="review")], complete=False)
    updated = store_results(refresh, {"2": {"id": "2", "affiliation": "ПГНИУ"}})
    by_id = {result["id"]: result for result in updated.results}
    assert set(by_id) == {"1", "2"}
    assert by_id["1"]["score"] == 100
    assert by_id["1"]["status"] == "confirmed"
    assert by_id["1"]["checked_at"] == before.isoformat()
    assert by_id["1"]["from_previous_update"] is True
    assert by_id["2"]["score"] == 50
    assert updated.last_complete_at == before
    assert updated.source_complete is False
    assert any("прежние сведения" in warning for warning in updated.warnings)


def test_partial_refresh_does_not_delete_articles_missing_from_new_response(owner):
    stored(owner, [row("1"), row("2", score=25, status="review")])
    refresh = job_for(owner, results=[row("1")], complete=False)
    updated = store_results(refresh, {})
    by_id = {result["id"]: result for result in updated.results}
    assert set(by_id) == {"1", "2"}
    assert by_id["2"]["score"] == 25
    assert by_id["2"]["from_previous_update"] is True


def test_retained_known_result_keeps_original_card_as_its_evidence(owner):
    snapshot, _, _ = stored(owner)
    original_card = snapshot.articles["1"]
    refresh = job_for(owner, results=[row("1", score=None, status="insufficient")], complete=False)
    updated = store_results(refresh, {"1": {"id": "1", "affiliation": "", "authors": []}})
    assert updated.results[0]["from_previous_update"] is True
    assert updated.articles["1"] == original_card


def test_complete_refresh_can_remove_records_absent_from_new_complete_list(owner):
    stored(owner, [row("1"), row("2")])
    refresh = job_for(owner, results=[row("1", score=25, status="review")], complete=True)
    after = timezone.now()
    with patch("elibrary.cache.timezone.now", return_value=after):
        updated = store_results(refresh, {})
    assert [result["id"] for result in updated.results] == ["1"]
    assert updated.results[0]["score"] == 25
    assert updated.last_complete_at == after
    assert updated.source_complete is True


def test_explicit_zero_is_preserved_as_known_data_when_new_data_is_missing(owner):
    _, _, before = stored(owner, [row("1", score=0, status="not_found")])
    refresh = job_for(owner, results=[row("1", score=None, status="insufficient")], complete=False)
    updated = store_results(refresh, {})
    assert updated.results[0]["score"] == 0
    assert updated.results[0]["status"] == "not_found"
    assert updated.results[0]["checked_at"] == before.isoformat()
    assert updated.results[0]["from_previous_update"] is True


def test_mark_attempt_only_changes_attempt_timestamp(owner):
    snapshot, previous_job, before = stored(owner)
    snapshot.last_error = "Предыдущее предупреждение"
    snapshot.save(update_fields=["last_error"])
    previous_results, previous_articles = snapshot.results, snapshot.articles
    attempt = job_for(owner, complete=False)
    after = before + timedelta(hours=1)
    with patch("elibrary.cache.timezone.now", return_value=after):
        mark_attempt(attempt)
    snapshot.refresh_from_db()
    assert snapshot.last_attempt_at == after
    assert snapshot.cached_at == before
    assert snapshot.last_complete_at == before
    assert snapshot.latest_job_id == previous_job.pk
    assert snapshot.results == previous_results
    assert snapshot.articles == previous_articles
    assert snapshot.last_error == "Предыдущее предупреждение"
    assert snapshot.source_complete is True


def test_successful_refresh_clears_previous_failure_without_losing_zero(owner):
    snapshot, _, _ = stored(owner)
    record_failure(job_for(owner, complete=False), "Временный отказ")
    refresh = job_for(owner, results=[row("1", score=0, status="not_found")])
    snapshot = store_results(refresh, {})
    assert snapshot.last_error == ""
    assert snapshot.results[0]["score"] == 0
    assert snapshot.latest_job_id == refresh.pk

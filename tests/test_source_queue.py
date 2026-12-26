"""Busy local browser/worker locks are queue contention, not source failure.

All source calls are mocked; these tests never visit eLibrary or use a session.
"""
from io import StringIO
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
import uuid

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from elibrary.cache import store_results
from elibrary.models import AuthorCache, CheckJob
from elibrary.services import process_job


@pytest.fixture
def owner(db):
    return get_user_model().objects.create_user(username="source-queue-owner")


def make_job(owner, **fields):
    return CheckJob.objects.create(
        owner=owner, request_key=uuid.uuid4(), parameters={
            "author_id": "384585", "author_name": "Миролюбова Татьяна Васильевна",
            "start_year": 2022, "end_year": 2026, "source_mode": "authenticated",
        }, **fields,
    )


def fixture_payload():
    item = {"id": "9001", "title": "Контрольная статья", "year": 2026,
            "publication_type": "journal_article", "url": "https://elibrary.ru/item.asp?id=9001"}
    article = {**item, "authors": [{"name": "Миролюбова Т. В.",
                                    "full_name": "Миролюбова Татьяна Васильевна",
                                    "author_id": "384585", "affiliation_indices": ["1"]}],
               "affiliations": [{"index": "1", "name": "ПГНИУ"}]}
    return {"pages": [{"author_id": "384585", "page": 1, "has_next": False, "items": [item]}],
            "articles": {"9001": article}, "warnings": []}


@pytest.mark.django_db
def test_busy_browser_requeues_without_recording_source_failure_or_changing_snapshot(owner):
    from elibrary.browser_source import BrowserSourceBusy

    previous = make_job(owner, state="completed", source_complete=True,
                        results=[{"id": "old", "status": "confirmed", "score": 100}])
    snapshot = store_results(previous, {"old": {"id": "old", "affiliation": "ПГНИУ"}})
    original = AuthorCache.objects.values().get(pk=snapshot.pk)
    job = make_job(owner)
    with patch("elibrary.collector.collect", side_effect=BrowserSourceBusy("занято")) as collect, \
         patch("elibrary.cache.record_failure") as record_failure:
        process_job(job)
    job.refresh_from_db()
    assert collect.call_count == 1
    assert job.state == "queued"
    assert job.retry_after is not None and job.retry_after > timezone.now()
    assert job.warnings == []
    assert job.results == []
    record_failure.assert_not_called()
    current = AuthorCache.objects.values().get(pk=snapshot.pk)
    # Attempt diagnostics may advance; a busy local browser must not alter the
    # successful snapshot, its dates, its source status, or its last error.
    assert current.pop("last_attempt_at") >= original.pop("last_attempt_at")
    assert current == original


@pytest.mark.django_db
def test_busy_job_can_succeed_on_next_processing_attempt(owner):
    from elibrary.browser_source import BrowserSourceBusy

    job = make_job(owner)
    with patch("elibrary.collector.collect", side_effect=BrowserSourceBusy("занято")):
        process_job(job)
    job.refresh_from_db()
    assert job.state == "queued"
    with patch("elibrary.collector.collect", return_value=fixture_payload()) as collect:
        process_job(job)
    job.refresh_from_db()
    assert collect.call_count == 1
    assert job.state in {"completed", "partial"}
    assert job.retry_after is None
    assert [result["id"] for result in job.results] == ["9001"]
    assert job.results[0]["score"] == 100
    assert not any("занято" in warning for warning in job.warnings)


@pytest.mark.django_db
def test_second_worker_once_refuses_lock_before_touching_existing_running_jobs(owner, settings):
    from elibrary.locking import LocalLockBusy

    running = make_job(owner, state="running", stage="Проверено записей 4 из 10",
                       processed=4, total=10)
    original = CheckJob.objects.values().get(pk=running.pk)
    with TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
        settings.LOCAL_DIR = Path(folder)
        with patch("elibrary.locking.LocalProcessLock.acquire", side_effect=LocalLockBusy("занято")), \
             patch("elibrary.management.commands.process_jobs.process_job") as process:
            with pytest.raises(CommandError):
                call_command("process_jobs", once=True, stdout=StringIO(), stderr=StringIO())
    process.assert_not_called()
    assert CheckJob.objects.values().get(pk=running.pk) == original


@pytest.mark.django_db
def test_worker_does_not_retry_a_busy_job_before_its_delay(owner, settings):
    job = make_job(owner, retry_after=timezone.now() + timedelta(seconds=30))
    with TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
        settings.LOCAL_DIR = Path(folder)
        with patch("elibrary.management.commands.process_jobs.process_job") as process:
            call_command("process_jobs", once=True, stdout=StringIO(), stderr=StringIO())
    process.assert_not_called()
    job.refresh_from_db()
    assert job.state == "queued"


def test_os_lock_rejects_second_holder_and_can_be_reacquired_after_release():
    from elibrary.locking import LocalLockBusy, LocalProcessLock

    with TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
        first = LocalProcessLock(Path(folder) / "worker.lock")
        second = LocalProcessLock(Path(folder) / "worker.lock")
        first.acquire()
        try:
            with pytest.raises(LocalLockBusy):
                second.acquire()
        finally:
            first.release()
        try:
            second.acquire()
        finally:
            second.release()


@pytest.mark.parametrize("failing_resource", ["context", "browser", "pw"])
def test_browser_cleanup_attempts_every_resource_and_releases_lock_on_close_error(failing_resource):
    from elibrary.browser_source import BrowserSource, BrowserSourceError

    source = BrowserSource()
    context, browser, playwright, lock = (MagicMock() for _ in range(4))
    source.context, source.browser, source.pw, source.lock = context, browser, playwright, lock
    resource, method = {"context": (context, "close"), "browser": (browser, "close"), "pw": (playwright, "stop")}[failing_resource]
    getattr(resource, method).side_effect = RuntimeError("Не удалось закрыть ресурс")
    with pytest.raises(BrowserSourceError):
        source.__exit__(None, None, None)
    context.close.assert_called_once_with()
    browser.close.assert_called_once_with()
    playwright.stop.assert_called_once_with()
    lock.release.assert_called_once_with()
    assert source.context is source.browser is source.pw is source.lock is None
    # A repeated shutdown must be safe and must not release another holder.
    source.__exit__(None, None, None)
    lock.release.assert_called_once_with()


def test_cleanup_failure_does_not_mask_original_exception():
    from elibrary.browser_source import BrowserSource

    source = BrowserSource()
    source.context, source.browser, source.pw, source.lock = (MagicMock() for _ in range(4))
    source.context.close.side_effect = RuntimeError("Не удалось закрыть ресурс")
    lock = source.lock
    original = ValueError("Исходная ошибка запроса")
    assert source.__exit__(type(original), original, None) is None
    lock.release.assert_called_once_with()

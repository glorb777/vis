from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from elibrary import collector
from elibrary.browser_source import BrowserSource, BrowserSourceError


def interactive_browser():
    source = BrowserSource(interactive=True, progress=Mock())
    source.page = Mock()
    source.page.url = 'https://elibrary.ru/captcha.asp'
    source.page.is_closed.return_value = False
    source.page.title.return_value = 'Статья'
    source.page.locator.return_value.count.return_value = 0
    source.page.locator.return_value.inner_text.return_value = 'Название'
    source.robot = Mock()
    source.robot.can_fetch.return_value = True
    return source


def test_wait_is_passive_and_resumes_only_on_return():
    source = interactive_browser()
    page = source.page
    urls = iter(['https://elibrary.ru/captcha.asp', 'https://elibrary.ru/item.asp?id=123'])
    page.wait_for_timeout.side_effect = lambda ms: setattr(page, 'url', next(urls))
    page.locator.side_effect = lambda query: Mock(
        count=Mock(return_value=int('bigtext' in query)), inner_text=Mock(return_value='Статья'))
    source._manual_check('/item.asp')
    assert page.wait_for_timeout.call_count == 2
    page.goto.assert_not_called()
    page.evaluate.assert_not_called()
    page.mouse.click.assert_not_called()


def test_manual_timeout_and_close_stop_the_job(monkeypatch):
    source = interactive_browser()
    source.page.is_closed.return_value = True
    with pytest.raises(BrowserSourceError, match='закрыто'):
        source._manual_check('/item.asp')
    clock = iter([0, 301])
    monkeypatch.setattr('elibrary.browser_source.time', SimpleNamespace(monotonic=lambda: next(clock)))
    with pytest.raises(BrowserSourceError, match='истекло'):
        source._manual_check('/item.asp')


def test_stop_on_second_page_denial(monkeypatch):
    source = Mock()
    source.fetch.side_effect = ['first page', collector.CollectionError('HTTP 429')]
    monkeypatch.setattr(collector, 'SourceClient', lambda: source)
    monkeypatch.setattr(collector, 'parse_author_list', lambda html: {
        'author_id':'42', 'page':1, 'has_next':True, 'items':[{'id':'12'}]})
    partial = collector.collect('42', 2022, 2026)
    assert partial['warnings'] == ['HTTP 429']
    assert len(partial['pages']) == 1
    assert source.fetch.call_count == 2
    source.close.assert_called_once()


@pytest.mark.parametrize('status', [403, 429])
def test_no_wait_or_retry_on_access_denial(status):
    source = interactive_browser()
    source.last = None
    source.page.goto.return_value = SimpleNamespace(status=status)
    with pytest.raises(BrowserSourceError, match=str(status)):
        source.fetch('/item.asp', params={'id':'123'})
    source.page.wait_for_timeout.assert_not_called()
    assert source.page.goto.call_count == 1

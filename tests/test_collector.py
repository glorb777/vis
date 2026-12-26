import httpx
import pytest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock
from elibrary.collector import SourceClient,CollectionError

def source(handler):
    client=httpx.Client(transport=httpx.MockTransport(handler))
    return SourceClient(client=client,sleeper=lambda n:None,clock=lambda:1000)

def test_robots_denial_prevents_fetch():
    calls=[]
    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200,text='User-agent: *\nDisallow: /item.asp\n')
    s=source(handler);s.prepare()
    with pytest.raises(CollectionError,match='robots'):s.fetch('/item.asp',params={'id':'1'})
    assert calls==['/robots.txt']

def test_network_auth_redirect_and_bad_robot_are_not_empty_results():
    s=source(lambda r:httpx.Response(200,text='<html>Вход</html>'))
    with pytest.raises(CollectionError,match='HTML'):s.prepare()
    s=source(lambda r:httpx.Response(302,headers={'Location':'https://example.com'}))
    with pytest.raises(CollectionError,match='перенаправил'):s.prepare()

def test_retry_is_bounded_and_external_urls_rejected():
    calls=[]
    def handler(request):
        calls.append(request.url.path);return httpx.Response(503,headers={'Retry-After':'1'})
    s=source(handler)
    with pytest.raises(CollectionError):s.prepare()
    assert len(calls)==3
    with pytest.raises(CollectionError):s._check_url('https://127.0.0.1/item.asp?id=1')
    with pytest.raises(CollectionError):s._check_url('https://elibrary.ru.evil.test/item.asp')


def test_rate_limit_does_not_trigger_another_request():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(429, headers={"Retry-After": "60"})

    with pytest.raises(CollectionError, match="429"):
        source(handler).prepare()
    assert calls == ["/robots.txt"]


@pytest.mark.parametrize("crawl_delay", [0, 20])
def test_browser_waits_between_robots_list_pagination_and_card(monkeypatch, crawl_delay):
    from elibrary import browser_source

    clock = 0
    transitions = []
    response = SimpleNamespace(status=200, text=lambda: f"User-agent: *\nCrawl-delay: {crawl_delay}\n")
    browser = browser_source.BrowserSource()
    browser.session_loaded = True
    page = browser.page = Mock()
    page.locator.return_value.inner_text.return_value = "Запись"
    page.locator.return_value.filter.return_value.all.return_value = []
    browser.save = Mock()

    def sleep(seconds):
        nonlocal clock
        clock += seconds

    def navigate(url, **kwargs):
        transitions.append(clock)
        sleep(2)
        page.url = url
        return response

    @contextmanager
    def expect_navigation(**kwargs):
        yield SimpleNamespace(value=response)

    monkeypatch.setattr(browser_source, "time", SimpleNamespace(monotonic=lambda: clock, sleep=sleep))
    page.goto.side_effect = navigate
    page.expect_navigation.side_effect = expect_navigation
    page.evaluate.side_effect = lambda js, data: navigate("https://elibrary.ru/author_items.asp")
    browser.prepare()
    browser.fetch("/author_items.asp", params={"authorid": "42"})
    browser.fetch("/author_items.asp", data={"authorid": "42", "pagenum": "2"})
    browser.fetch("/item.asp", params={"id": "101"})
    step = max(10, crawl_delay) + 2
    assert transitions == [0, step, 2 * step, 3 * step]

"""A small public-page collector. It never imports cookies or bypasses a block."""
import time
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser
import httpx
from .parser import parse_article,parse_author_list,ParserError

BASE='https://elibrary.ru'
UA='ISMME-Affiliation-MVP/0.1'
MIN_PAGE_DELAY=10.0

class CollectionError(ValueError):
    pass

class SourceClient:
    def __init__(self,client=None,sleeper=time.sleep,clock=time.monotonic):
        self.client=client or httpx.Client(timeout=20,follow_redirects=False,headers={'User-Agent':UA})
        self.sleeper=sleeper;self.clock=clock;self.last=None;self.delay=MIN_PAGE_DELAY;self.robot=None

    def close(self):
        self.client.close()

    def _check_url(self,url):
        parsed=urlparse(url)
        if parsed.scheme!='https' or parsed.hostname not in ['elibrary.ru','www.elibrary.ru'] or parsed.port not in [None,443] or parsed.username:
            raise CollectionError('Источник перенаправил запрос на неподдерживаемый адрес.')
        if parsed.path not in ['/robots.txt','/author_items.asp','/item.asp','/ip_blocked.asp','/defaultx.asp']:
            raise CollectionError('Получен неожиданный маршрут источника; сбор остановлен.')

    def _request(self,method,url,**kwargs):
        self._check_url(url)
        for attempt in range(3):
            if self.last is not None:
                wait=self.delay-(self.clock()-self.last)
                if wait>0:self.sleeper(wait)
            try:
                response=self.client.request(method,url,**kwargs)
            except httpx.HTTPError as exc:
                raise CollectionError('Сетевая ошибка eLibrary. Попробуйте позже.') from exc
            finally:
                self.last=self.clock()
            if response.status_code==429:
                raise CollectionError('eLibrary ограничила частоту запросов (HTTP 429). Сбор остановлен.')
            if response.status_code>=500:
                if attempt==2:
                    raise CollectionError('Источник ограничил запросы или временно недоступен. Сбор остановлен.')
                retry=response.headers.get('Retry-After','')
                seconds=int(retry) if retry.isdigit() else 10*(attempt+1)
                # Never shorten the requested wait. Defer very long waits to another run.
                if seconds>120:
                    raise CollectionError('Источник просит повторить запрос позднее. Сбор остановлен с сохранением результата.')
                self.sleeper(max(self.delay,seconds));continue
            if 300<=response.status_code<400:
                raise CollectionError('Источник перенаправил запрос. Возможны требование входа или ограничение доступа; автоматический переход не выполнялся.')
            if response.status_code!=200:
                raise CollectionError(f'Источник вернул HTTP {response.status_code}. Автоматический сбор остановлен.')
            return response
        raise CollectionError('Не удалось получить страницу.')

    def prepare(self):
        response=self._request('GET',BASE+'/robots.txt')
        if '<html' in response.text[:1000].lower():
            raise CollectionError('Вместо robots.txt источник вернул HTML. Правила сбора не удалось проверить.')
        self.robot=RobotFileParser();self.robot.parse(response.text.splitlines())
        delay=self.robot.crawl_delay(UA) or self.robot.crawl_delay('*')
        if delay is not None:self.delay=max(self.delay,float(delay))
        rate=self.robot.request_rate(UA) or self.robot.request_rate('*')
        if rate and rate.requests:self.delay=max(self.delay,rate.seconds/rate.requests)

    def fetch(self,path,params=None,data=None):
        url=BASE+path
        self._check_url(url)
        if self.robot is None:
            raise CollectionError('Правила robots.txt ещё не проверены.')
        full=str(httpx.URL(url,params=params)) if params else url
        if not self.robot.can_fetch(UA,full):
            raise CollectionError('Сбор этой страницы запрещён robots.txt для приложения.')
        response=self._request('POST' if data else 'GET',url,params=params,data=data)
        return response.text

def collect(author_id,start_year,end_year,progress=lambda text:None,*,authenticated=False,all_publications=False,interactive=False):
    if authenticated:
        from .browser_source import BrowserSource
        source=BrowserSource(interactive=interactive, progress=progress).__enter__()
    else:source=SourceClient()
    pages=[];articles={};warnings=[]
    try:
        progress('Проверка доступности источника и robots.txt');source.prepare()
        for n in range(1,31):
            progress(f'Получение страницы списка {n}')
            try:
                html=source.fetch('/author_items.asp',params={'authorid':author_id}) if n==1 else source.fetch('/author_items.asp',data={'authorid':author_id,'pagenum':str(n),'show_refs':'1','hide_doubles':'1'})
                page=parse_author_list(html)
                if str(page.get('author_id'))!=str(author_id) or page.get('page')!=n:
                    raise CollectionError('Источник вернул другую страницу списка. Пагинация не подтверждена.')
                pages.append(page)
                if not page.get('has_next'):break
            except ValueError as exc:
                if not pages:raise CollectionError(str(exc))
                # Do not start requesting article cards after a pagination block.
                return {'pages':pages,'articles':articles,'warnings':[str(exc)]}
        if pages and pages[-1].get('has_next'):
            warnings.append('Получены не все страницы списка. За один запуск обрабатывается до 30 страниц.')
        from .services import relevant_items
        items,_=relevant_items(pages,start_year,end_year,all_publications=all_publications)
        for index,item in enumerate(items[:300],1):
            progress(f'Получение карточки {index} из {min(len(items),300)}')
            try:
                card=parse_article(source.fetch('/item.asp',params={'id':item['id']}))
                if str(card['id'])!=str(item['id']):
                    raise CollectionError('Источник вернул карточку с другим ID. Сбор остановлен без подмены статьи.')
                articles[str(item['id'])]=card
            except ValueError as exc:
                warnings.append(f'Карточка {item["id"]}: {exc}');break
        if len(items)>300:warnings.append('Достигнут лимит: 300 карточек за запуск; результат неполный.')
        return {'pages':pages,'articles':articles,'warnings':warnings}
    finally:
        source.close()

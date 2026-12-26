"""Normal eLibrary browser access; only an encrypted session is persisted on Windows."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import time
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser
from .collector import MIN_PAGE_DELAY
from .locking import LocalProcessLock,LocalLockBusy

ROOT=Path(__file__).resolve().parent.parent
LOCAL=ROOT/'.local'
STATE=LOCAL/'source-session.bin'
STATUS=LOCAL/'source-status.json'

class BrowserSourceError(ValueError):
    pass

class BrowserSourceBusy(BrowserSourceError):
    """A temporary local contention, not an access failure at eLibrary."""
    pass

class Blob(ctypes.Structure):
    _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_byte))]

def protect(raw,decrypt=False):
    if os.name!='nt':
        raise BrowserSourceError('Сохранение сессии в этой версии поддерживается на Windows.')
    buffer=ctypes.create_string_buffer(raw)
    source=Blob(len(raw),ctypes.cast(buffer,ctypes.POINTER(ctypes.c_byte)))
    target=Blob()
    crypt=ctypes.windll.crypt32
    ok=crypt.CryptUnprotectData(ctypes.byref(source),None,None,None,None,1,ctypes.byref(target)) if decrypt else crypt.CryptProtectData(ctypes.byref(source),'eLibrary local session',None,None,None,1,ctypes.byref(target))
    if not ok:raise BrowserSourceError('Не удалось открыть защищённую сессию. Выполните вход заново.')
    try:return ctypes.string_at(target.data,target.size)
    finally:ctypes.windll.kernel32.LocalFree(target.data)

def status_info():
    try:return json.loads(STATUS.read_text(encoding='utf-8'))
    except (OSError,ValueError):return {'connected':False,'message':'Вход в eLibrary ещё не выполнен.'}

def _status(connected,message):
    LOCAL.mkdir(exist_ok=True)
    STATUS.write_text(json.dumps({'connected':connected,'message':message,'checked_at':time.time()},ensure_ascii=False),encoding='utf-8')

class BrowserSource:
    def __init__(self, *, interactive=False, progress=None):
        self.interactive = interactive
        self.progress = progress or (lambda message: None)

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self.lock=None;self.pw=None;self.browser=None;self.context=None
        self.delay=MIN_PAGE_DELAY;self.last=None;self.robot=None
        LOCAL.mkdir(exist_ok=True)
        try:
            self.lock=LocalProcessLock(LOCAL/'source.lock')
            try:self.lock.acquire()
            except LocalLockBusy:raise BrowserSourceBusy('Доступ к eLibrary временно занят другим обращением.') from None
            self.pw=sync_playwright().start()
            locations=[Path(os.environ.get('PROGRAMFILES','C:/Program Files'))/'Google/Chrome/Application/chrome.exe',
                       Path(os.environ.get('PROGRAMFILES(X86)','C:/Program Files (x86)'))/'Microsoft/Edge/Application/msedge.exe']
            executable=next((str(p) for p in locations if p.exists()),None)
            if not executable:raise BrowserSourceError('Для подключения eLibrary требуется установленный Chrome или Edge.')
            self.browser=self.pw.chromium.launch(executable_path=executable,headless=not self.interactive)
            state=None
            if STATE.exists():
                try:state=json.loads(protect(STATE.read_bytes(),decrypt=True))
                except (ValueError,OSError,BrowserSourceError):state=None
            self.context=self.browser.new_context(storage_state=state)
            self.session_loaded=bool(state)
            self.page=self.context.new_page()
            self.page.set_default_timeout(15000)
            return self
        except Exception:
            self._cleanup();raise

    def __exit__(self,*args):
        errors=self._cleanup()
        if errors and (not args or args[0] is None):
            raise BrowserSourceError('Не удалось полностью закрыть браузер источника. Локальная блокировка освобождена.')

    def _cleanup(self):
        errors=[]
        try:
            for attribute,method in [('context','close'),('browser','close'),('pw','stop')]:
                resource=getattr(self,attribute,None)
                setattr(self,attribute,None)
                if resource is not None:
                    try:getattr(resource,method)()
                    except Exception as exc:errors.append(type(exc).__name__)
        finally:
            if self.lock is not None:
                try:self.lock.release()
                except OSError as exc:errors.append(type(exc).__name__)
                self.lock=None
        return errors

    def close(self):
        self.__exit__(None,None,None)

    def save(self):
        raw=json.dumps(self.context.storage_state()).encode('utf-8')
        STATE.write_bytes(protect(raw))
        self.session_loaded=True

    @staticmethod
    def _allowed(url):
        u=urlparse(url)
        return u.scheme=='https' and u.hostname in {'elibrary.ru','www.elibrary.ru'} and not u.username and u.port in {None,443}

    def _manual_check(self, expected_path=None, *, login_form=False):
        """Wait locally for the person to finish. No reloads or simulated input."""
        if not self.interactive:
            raise BrowserSourceError('Требуется ручная проверка. Откройте eLibrary в режиме с окном браузера.')
        self.progress('В окне eLibrary пройдите проверку вручную. Ожидаем возврата на страницу до 5 минут.')
        self.page.bring_to_front()
        limit = time.monotonic() + 300
        while time.monotonic() < limit:
            if self.page.is_closed():
                raise BrowserSourceError('Окно eLibrary закрыто. Проверка остановлена.')
            self.page.wait_for_timeout(1000)
            url = self.page.url
            if not self._allowed(url):
                raise BrowserSourceError('Неожиданное перенаправление при ручной проверке.')
            if expected_path and urlparse(url).path != expected_path:
                continue
            if expected_path and not self.robot.can_fetch('ISMME-Affiliation-MVP', url):
                raise BrowserSourceError('robots.txt запрещает сбор этой страницы.')
            if self._challenge():
                continue
            body = self.page.locator('body').inner_text()
            if login_form:
                if urlparse(url).path == '/defaultx.asp' and self.page.locator('#password').count():
                    return
                continue
            if 'доступ к данной странице' in body.lower() or 'Незарегистрированный пользователь' in body:
                raise BrowserSourceError('Доступ не подтверждён. Сбор остановлен.')
            if expected_path:
                selector = 'input[name="authorid"]' if expected_path == '/author_items.asp' else 'p.bigtext, link[rel="canonical"]'
                if not self.page.locator(selector).count():
                    continue
            elif not body.strip() or self.page.locator('#password').count():
                continue
            self.progress('Ручная проверка завершена. Проверяем открытую страницу.')
            return
        raise BrowserSourceError('Время ожидания ручной проверки истекло. Сбор остановлен.')

    def _challenge(self):
        return ('captcha' in self.page.url.lower()
                or self.page.locator('input[name="captcha"], img[src*="captcha"], iframe[src*="captcha" i]').count() > 0
                or any(word in self.page.title().lower() for word in ('captcha', 'проверка безопасности')))

    def login(self,login,password):
        if not login or not password:raise BrowserSourceError('Введите логин и пароль eLibrary.')
        stage='открытие формы'
        try:
            response=self.page.goto('https://www.elibrary.ru/defaultx.asp',wait_until='domcontentloaded',timeout=30000)
            if not self._allowed(self.page.url):raise BrowserSourceError('Неожиданный адрес формы входа. Авторизация остановлена.')
            if not response or response.status >= 400:
                raise BrowserSourceError('Сайт не разрешил вход. Попробуйте позже.')
            if self.interactive and self._challenge():
                self._manual_check(login_form=True)
            stage='ввод логина'
            self.page.locator('input#login').fill(login)
            stage='ввод пароля'
            self.page.locator('#password').fill(password)
            stage='отправка формы'
            with self.page.expect_navigation(wait_until='domcontentloaded',timeout=30000) as navigation:
                self.page.evaluate('check_all()')
            stage='проверка входа'
            response=navigation.value
            if not response or response.status >= 400 or not self._allowed(self.page.url):
                raise BrowserSourceError('Вход не подтверждён. Доступ к сайту ограничен.')
            if self.interactive and self._challenge():
                self._manual_check()
            body=self.page.locator('body').inner_text()
            if not self._allowed(self.page.url) or 'Незарегистрированный пользователь' in body or self.page.locator('#password').count():
                _status(False,'Вход не подтверждён. Проверьте данные или откройте eLibrary вручную.')
                raise BrowserSourceError('Вход не подтверждён. Возможны неверные данные, CAPTCHA или ограничение источника.')
            stage='сохранение защищённой сессии'
            self.save();_status(True,'Сессия eLibrary подключена. Пароль не сохраняется.')
            return status_info()
        except BrowserSourceError:raise
        except Exception as exc:
            _status(False,'Не удалось завершить вход через браузер.')
            raise BrowserSourceError(f'Вход не завершён: {stage} ({type(exc).__name__}). При CAPTCHA требуется ручной вход.') from None

    def prepare(self):
        try:
            if not self.session_loaded:
                raise BrowserSourceError('Подключите аккаунт eLibrary перед обновлением профиля.')
            response=self.page.goto('https://elibrary.ru/robots.txt',wait_until='domcontentloaded',timeout=30000)
            self.last=time.monotonic()
            text=response.text() if response else ''
            if not response or response.status!=200 or '<html' in text[:1000].lower():
                raise BrowserSourceError('Не удалось получить robots.txt. Автоматический обход не выполняется.')
            self.robot=RobotFileParser();self.robot.parse(text.splitlines())
            self.delay=max(MIN_PAGE_DELAY,self.robot.crawl_delay('ISMME-Affiliation-MVP') or 0)
            rate=self.robot.request_rate('ISMME-Affiliation-MVP')
            if rate and rate.requests:self.delay=max(self.delay,rate.seconds/rate.requests)
        except BrowserSourceError:raise
        except Exception:raise BrowserSourceError('Не удалось проверить правила обхода eLibrary.') from None

    def fetch(self,path,params=None,data=None):
        from urllib.parse import urlencode
        url='https://elibrary.ru'+path
        full=url+('?' + urlencode(params) if params else '')
        if not self._allowed(full) or path not in {'/author_items.asp','/item.asp'}:
            raise BrowserSourceError('Неподдерживаемый адрес источника.')
        if self.robot is None or not self.robot.can_fetch('ISMME-Affiliation-MVP',full):
            raise BrowserSourceError('robots.txt не разрешает автоматическое получение этой страницы.')
        if self.last is not None:
            wait=self.delay-(time.monotonic()-self.last)
            if wait>0:time.sleep(wait)
        try:
            if data:
                # Pagination uses the site's own observed form and its page field.
                with self.page.expect_navigation(wait_until='domcontentloaded',timeout=30000) as navigation:
                    self.page.evaluate("""data=>{const f=document.forms['results'];if(!f)throw Error('form');for(const [k,v] of Object.entries(data)){let e=f.elements.namedItem(k);if(!e){e=document.createElement('input');e.type='hidden';e.name=k;f.appendChild(e)}e.value=v}f.action='/author_items.asp';f.method='post';f.submit()}""",data)
                response=navigation.value
            else:response=self.page.goto(full,wait_until='domcontentloaded',timeout=30000)
            if not self._allowed(self.page.url):raise BrowserSourceError('Неожиданное перенаправление источника.')
            if response and response.status in {403,429}:
                raise BrowserSourceError(f'eLibrary ограничила запросы (HTTP {response.status}). Сбор остановлен.')
            if not response or response.status >= 400:
                raise BrowserSourceError('Страница недоступна. Сбор остановлен.')
            if self.interactive and self._challenge():
                self._manual_check(path)
            body=self.page.locator('body').inner_text()
            if 'доступ к данной странице' in body.lower() or 'captcha' in self.page.url.lower() or 'Незарегистрированный пользователь' in body:
                _status(False,'Источник требует повторного входа или ограничил доступ.')
                raise BrowserSourceError('Источник ограничил доступ или требует CAPTCHA. Обход остановлен.')
            if path=='/item.asp':
                spans=self.page.locator('div').filter(has=self.page.locator('img[src*="about_author"]')).locator('span.help')
                # Keep the number of normal hover operations bounded.
                targets=self.page.locator('span.help').filter(has=self.page.locator('b')).all()[:12]
                for target in targets:
                    try:target.hover(timeout=1200);self.page.wait_for_timeout(500)
                    except Exception:continue
            self.save()
            return self.page.content()
        except BrowserSourceError:raise
        except Exception:raise BrowserSourceError('Браузер не смог получить страницу eLibrary. Сохранённые данные оставлены без изменений.') from None
        finally:self.last=time.monotonic()

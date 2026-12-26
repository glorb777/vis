"""One local command starts both the web app and its sequential job worker."""
from pathlib import Path
import os
import signal
import socket
import subprocess
import sys
import time
import webbrowser

ROOT=Path(__file__).resolve().parent
PACKAGES=ROOT/'.packages'
os.environ['PYTHONPATH']=str(PACKAGES)+os.pathsep+str(ROOT)+os.pathsep+os.environ.get('PYTHONPATH','')
sys.path.insert(0,str(PACKAGES))

def command(*args):
    return [sys.executable,str(ROOT/'manage.py'),*args]

def main():
    os.chdir(ROOT)
    try:
        import django,bs4,httpx,docx,openpyxl,rapidfuzz,pdfplumber,playwright
    except ImportError:
        print('Подготовка компонентов приложения. Это нужно только при первом запуске.')
        subprocess.check_call([sys.executable,'-m','pip','install','--target',str(PACKAGES),'-r',str(ROOT/'requirements.txt')])
    with socket.socket() as probe:
        probe.settimeout(.5)
        if probe.connect_ex(('127.0.0.1',8765))==0:
            print('Порт 8765 уже занят. Если приложение запущено, откройте http://127.0.0.1:8765')
            webbrowser.open('http://127.0.0.1:8765');return
    subprocess.check_call(command('migrate','--noinput'))
    subprocess.check_call(command('setup_local'))
    subprocess.check_call(command('import_teachers'))
    local=ROOT/'.local';local.mkdir(exist_ok=True)
    if '--no-browser' not in sys.argv:
        access=local/'Доступ.txt'
        if os.name=='nt' and access.exists():os.startfile(str(access))
    worker_log=(local/'worker.log').open('a',encoding='utf-8')
    worker=subprocess.Popen(command('process_jobs'),stdout=worker_log,stderr=worker_log,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    server=subprocess.Popen(command('runserver','127.0.0.1:8765','--noreload'))
    try:
        for _ in range(30):
            with socket.socket() as probe:
                probe.settimeout(.5)
                if probe.connect_ex(('127.0.0.1',8765))==0:break
            if server.poll() is not None:raise RuntimeError('Веб-приложение не запустилось.')
            time.sleep(.3)
        if '--no-browser' not in sys.argv:webbrowser.open('http://127.0.0.1:8765')
        print('Приложение: http://127.0.0.1:8765. Для остановки нажмите Ctrl+C.')
        server.wait()
    except KeyboardInterrupt:
        pass
    finally:
        for process in [worker,server]:
            if process.poll() is None:process.terminate()
        for process in [worker,server]:
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:process.kill()
        worker_log.close()

if __name__=='__main__':main()

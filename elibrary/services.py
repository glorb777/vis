from pathlib import Path
import json
from .parser import parse_author_list, parse_article, ParserError
from .scoring import evaluate_article
from .models import CheckJob

SEED=Path(__file__).resolve().parent.parent/'data'/'sample.json'

def decode_html(raw):
    for encoding in ['utf-8-sig','cp1251']:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise ValueError('Не удалось прочитать кодировку HTML-файла.')

def build_payload(mode,files,author_id):
    if mode=='demo':
        if str(author_id)!='384585':
            raise ValueError('Сохранённый пример относится только к Миролюбовой, AuthorID 384585. Для другого автора выберите сбор через eLibrary или загрузку страниц.')
        if not SEED.exists():
            raise ValueError('Пример ещё не подготовлен. Загрузите сохранённые HTML-файлы.')
        return json.loads(SEED.read_text(encoding='utf-8'))
    if mode in ['live','authenticated']:
        return {}
    pages=[];articles={};warnings=[]
    for f in files:
        text=decode_html(f.read())
        try:
            page=parse_author_list(text)
        except ParserError:
            page=None
        if page and page.get('author_id'):
            if str(page['author_id'])!=str(author_id):
                raise ValueError('AuthorID загруженного списка не совпадает с выбранным автором.')
            pages.append(page);continue
        try:
            article=parse_article(text)
        except ParserError as exc:
            raise ValueError(f'Файл «{f.name}» не распознан как карточка статьи или список выбранного автора: {exc}')
        articles[str(article['id'])]=article
    if not pages:
        raise ValueError('Нужен HTML списка публикаций, привязанного к AuthorID. Общая поисковая выдача не подходит.')
    return {'pages':pages,'articles':articles,'warnings':warnings}

def relevant_items(pages,lo,hi,*,all_publications=False):
    items={}
    skipped=0
    for page in pages:
        for item in page.get('items',[]):
            if item.get('kind')=='reference':
                skipped+=1;continue
            year=item.get('year')
            if year is not None and not lo<=int(year)<=hi:
                continue
            if not all_publications and item.get('publication_type') not in {'journal_article','unknown',None}:
                skipped+=1;continue
            items.setdefault(str(item['id']),item)
    return list(items.values()),skipped

def list_complete(pages):
    nums={int(p.get('page',1)) for p in pages}
    if not nums or min(nums)!=1 or nums!=set(range(1,max(nums)+1)):
        return False
    return any(int(p.get('page',1))==max(nums) and not p.get('has_next',False) for p in pages)

def process_job(job):
    p=job.parameters
    all_publications=p.get('publication_scope')=='all'
    job.state='running';job.stage='Подготовка списка публикаций';job.retry_after=None
    job.save(update_fields=['state','stage','retry_after'])
    from .cache import mark_attempt,record_failure,store_results
    mark_attempt(job)
    payload=job.payload
    warnings=[]
    if p['source_mode'] in ['live','authenticated']:
        from .collector import collect, CollectionError
        from .browser_source import BrowserSourceBusy
        try:
            # Browser automation owns an event loop. Keep all Django ORM writes
            # in the worker's synchronous main thread via a progress queue.
            from concurrent.futures import ThreadPoolExecutor
            from queue import Queue,Empty
            progress=Queue()
            with ThreadPoolExecutor(max_workers=1) as executor:
                options={'authenticated':p['source_mode']=='authenticated'}
                if options['authenticated'] and p.get('interactive'):
                    options['interactive']=True
                if all_publications:options['all_publications']=True
                future=executor.submit(collect,p['author_id'],p['start_year'],p['end_year'],progress.put,**options)
                while not future.done():
                    try:update_stage(job,progress.get(timeout=.2))
                    except Empty:pass
                payload=future.result()
        except BrowserSourceBusy:
            from datetime import timedelta
            from django.utils import timezone
            job.state='queued';job.stage='Ожидаем завершения другого обращения к eLibrary. Проверка продолжится автоматически.'
            job.retry_after=timezone.now()+timedelta(seconds=3)
            job.warnings=[]
            job.save(update_fields=['state','stage','retry_after','warnings'])
            return
        except ValueError as exc:
            job.state='blocked';job.stage='Источник недоступен для автоматического сбора';job.warnings=[str(exc)]
            job.save(update_fields=['state','stage','warnings']);record_failure(job,str(exc));return
    pages=payload.get('pages',[]);articles=payload.get('articles',{})
    warnings.extend(payload.get('warnings',[]))
    if not list_complete(pages):
        warnings.append('Загружены не все страницы списка автора. Полнота выборки не подтверждена.')
    if p['source_mode']=='demo':
        warnings.append('Обрабатываются сохранённые страницы, предоставленные пользователем. Актуальный сбор с eLibrary не выполнялся.')
    items,skipped=relevant_items(pages,p['start_year'],p['end_year'],all_publications=all_publications)
    # The explicit type in the full card is authoritative over list heuristics.
    eligible=[];other_types=0
    for item in items:
        card=articles.get(str(item['id']))
        card_type=card.get('publication_type') if card else None
        if not all_publications and card_type not in {None,'unknown','journal_article'}:
            other_types+=1;continue
        if card_type and card_type!='unknown':
            item={**item,'publication_type':card_type}
        if card:
            item={**item,'type_label':card.get('type_label',''),'doi':card.get('doi','')}
        eligible.append(item)
    items=eligible
    if other_types:
        warnings.append(f'Исключено {other_types} записей: по полной карточке это не журнальные статьи.')
    unknown_type=sum(item.get('publication_type')=='unknown' for item in items)
    if unknown_type and all_publications:
        warnings.append(f'У {unknown_type} записей не удалось определить тип публикации. Они показаны в «Других публикациях».')
    elif unknown_type:
        warnings.append(f'Для {unknown_type} записей тип публикации не установлен по списку. Это кандидаты для ручной проверки, а не подтверждённые журнальные статьи.')
    if skipped:
        warnings.append('Записи из списков литературы и явно определённые другие типы публикаций исключены.')
    job.total=len(items);job.save(update_fields=['total'])
    results=[];missing=0
    for index,item in enumerate(items,1):
        article=articles.get(str(item['id']))
        if not article:
            missing+=1
            verdict={'status':'insufficient','score':None,'category':'Оценка не рассчитана','affiliation':'',
                     'explanation':'Карточка статьи не загружена. По одному списку публикаций проверить аффилиацию нельзя.',
                     'author_verified':False}
        else:
            verdict=evaluate_article(article,target_id=p['author_id'],target_name=p['author_name'],trusted_list=True)
        if item.get('year') is None:
            verdict={'status':'insufficient','score':None,'category':'Оценка не рассчитана','affiliation':'',
                     'explanation':'Год публикации не установлен; принадлежность выбранному периоду требует проверки.',
                     'author_verified':False}
        elif item.get('publication_type')=='unknown' and not article:
            verdict['explanation']+=' Тип публикации по списку также не установлен.'
        results.append({**item,**verdict,'origin_mode':p['source_mode']})
        job.processed=index;job.stage=f'Проверено записей: {index} из {len(items)}'
        job.save(update_fields=['processed','stage'])
    if missing:
        warnings.append(f'Без карточек осталось {missing} из {len(items)} записей. Для них оценка аффилиации не рассчитывалась.')
    job.results=results;job.warnings=list(dict.fromkeys(warnings))
    job.source_complete=list_complete(pages) and not missing and not payload.get('warnings')
    job.state='completed' if job.source_complete else 'partial'
    job.stage='Проверка завершена' if job.source_complete else 'Проверка завершена по доступным данным'
    job.payload={}  # Parsed records are enough; no uploaded page or session is retained.
    job.save(update_fields=['results','warnings','source_complete','state','stage','payload'])
    store_results(job,articles)

def update_stage(job,text):
    job.stage=text[:250];job.save(update_fields=['stage'])

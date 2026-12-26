"""Per-user author snapshots. A failed refresh never destroys a good record."""
from django.utils import timezone
from .models import AuthorCache,Teacher

def get_cache(job):
    p=job.parameters
    teacher,_=Teacher.objects.get_or_create(author_id=p['author_id'],defaults={'name':p['author_name']})
    cache,_=AuthorCache.objects.get_or_create(owner=job.owner,teacher=teacher,start_year=p['start_year'],end_year=p['end_year'])
    return cache

def mark_attempt(job):
    cache=get_cache(job)
    cache.last_attempt_at=timezone.now();cache.save(update_fields=['last_attempt_at'])

def record_failure(job,message):
    cache=get_cache(job)
    cache.last_error=str(message)[:1500];cache.last_attempt_at=timezone.now()
    cache.save(update_fields=['last_error','last_attempt_at'])

def store_results(job,articles):
    cache=get_cache(job);now=timezone.now()
    old={str(r['id']):r for r in cache.results}
    current={str(r['id']):{**r,'checked_at':now.isoformat()} for r in job.results}
    retained=0;retained_ids=set()
    for key,row in old.items():
        replacement=current.get(key)
        if replacement is None or (replacement.get('status')=='insufficient' and row.get('status')!='insufficient'):
            if not job.source_complete or replacement is not None:
                current[key]={**row,'from_previous_update':True};retained+=1;retained_ids.add(key)
    cache.results=list(current.values())
    merged_articles={**cache.articles,**articles}
    for key in retained_ids:
        if key in cache.articles:merged_articles[key]=cache.articles[key]
    cache.articles={key:value for key,value in merged_articles.items() if key in current}
    cache.warnings=list(job.warnings)
    if retained:
        cache.warnings.append(f'Сохранены прежние сведения для {retained} записей: новое обновление их не подтвердило. Даты проверки указаны отдельно.')
    cache.source_complete=job.source_complete
    cache.cached_at=now;cache.last_attempt_at=now;cache.latest_job=job
    cache.last_error=''
    if job.source_complete:cache.last_complete_at=now
    cache.save()
    return cache

from collections import Counter
import uuid
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods
from django.utils import timezone
from .categories import SEARCH_TABS, filter_results
from .forms import CheckForm,SourceLoginForm
from .models import CheckJob,Teacher,AuthorCache
from .reports import make_docx, make_xlsx, STATUS_LABELS
from .services import build_payload

@login_required
@require_http_methods(['GET','POST'])
def home(request):
    category=search_category(request)
    form=CheckForm(request.POST or None, request.FILES or None,initial={'author_id':request.GET.get('author','384585')})
    if request.method=='POST' and form.is_valid():
        data=form.cleaned_data
        existing=CheckJob.objects.filter(owner=request.user,request_key=data['request_key']).first()
        if existing:
            return redirect('detail',pk=existing.pk)
        try:
            payload=build_payload(data['source_mode'], [],data['author_id'])
        except (ValueError,UnicodeError) as exc:
            form.add_error(None,str(exc))
        else:
            parameters={k:data[k] for k in ['author_id','start_year','end_year','source_mode']}
            parameters.update(publication_scope='all', view_category=category,
                              interactive=request.POST.get('interactive')=='on')
            teacher=Teacher.objects.filter(author_id=data['author_id']).first()
            parameters['author_name']=teacher.name if teacher else 'Миролюбова Татьяна Васильевна'
            try:
                job=CheckJob.objects.create(owner=request.user,request_key=data['request_key'],parameters=parameters,payload=payload)
            except IntegrityError:
                job=CheckJob.objects.get(owner=request.user,request_key=data['request_key'])
            return redirect('detail',pk=job.pk)
    from .browser_source import status_info
    return render(request,'dashboard.html',{'form':form,'source_status':status_info(),**search_tabs(category),
       'profiles':AuthorCache.objects.filter(owner=request.user,cached_at__isnull=False).select_related('teacher').order_by('-cached_at')[:20],
       'teachers_count':Teacher.objects.count()})

def owned(request,pk):
    return get_object_or_404(CheckJob,pk=pk,owner=request.user)

def search_category(request, default='all'):
    category=request.GET.get('type', default)
    if category not in SEARCH_TABS:raise Http404
    return category


def search_tabs(category):
    return {'category':category, 'search_tabs':SEARCH_TABS.items()}


def context_for(job, category='all'):
    rows=filter_results(job.results,category)
    counts=Counter(r.get('status','insufficient') for r in rows)
    return {'job':job,'finished':job.state in ['completed','partial','blocked','failed'],
            'ready':job.state in ['completed','partial'],
            **search_tabs(category),
            'counts':{'total':len(rows),**{s:counts[s] for s in STATUS_LABELS}},
            'rows':[{**r,'status_label':STATUS_LABELS.get(r.get('status'),'Недостаточно данных')} for r in rows]}

@login_required
@require_http_methods(['GET','POST'])
def source_access(request):
    from .browser_source import BrowserSource,BrowserSourceError,status_info
    form=SourceLoginForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        try:
            with BrowserSource(interactive=request.POST.get('interactive')=='on') as source:
                source.login(form.cleaned_data['login'],form.cleaned_data['password'])
        except BrowserSourceError as exc:form.add_error(None,str(exc))
        except Exception:form.add_error(None,'Не удалось открыть браузер источника. Попробуйте позже.')
        else:return redirect('source_access')
        finally:form.cleaned_data.pop('password',None)
    return render(request,'source.html',{'form':form,'source_status':status_info()})

def _period(request):
    from datetime import date
    year=date.today().year
    try:lo=int(request.GET.get('start_year',request.POST.get('start_year',year-4)));hi=int(request.GET.get('end_year',request.POST.get('end_year',year)))
    except (ValueError,TypeError):raise Http404
    if not year-4<=lo<=hi<=year:raise Http404
    return lo,hi

@login_required
@require_GET
def profile(request,author_id):
    from .browser_source import status_info
    teacher=get_object_or_404(Teacher,author_id=author_id);lo,hi=_period(request)
    snapshot=AuthorCache.objects.filter(owner=request.user,teacher=teacher,start_year=lo,end_year=hi).first()
    category=search_category(request)
    rows=filter_results(snapshot.results,category) if snapshot else []
    counts=Counter(r.get('status','insufficient') for r in rows)
    return render(request,'profile.html',{'teacher':teacher,'snapshot':snapshot,'start_year':lo,'end_year':hi,
        **search_tabs(category),'source_status':status_info(),'counts':{'total':len(rows),**{k:counts[k] for k in STATUS_LABELS}},
        'rows':[{**r,'status_label':STATUS_LABELS.get(r.get('status'),'Недостаточно данных')} for r in rows]})

@login_required
@require_http_methods(['POST'])
def refresh_profile(request,author_id):
    teacher=get_object_or_404(Teacher,author_id=author_id);lo,hi=_period(request)
    active=CheckJob.objects.filter(owner=request.user,state__in=['queued','running'],parameters__author_id=author_id).first()
    if active:return redirect('detail',pk=active.pk)
    job=CheckJob.objects.create(owner=request.user,request_key=uuid.uuid4(),parameters={
        'author_id':teacher.author_id,'author_name':teacher.name,'start_year':lo,'end_year':hi,'source_mode':'authenticated',
        'publication_scope':'all','view_category':search_category(request),
        'interactive':request.POST.get('interactive')=='on'},payload={})
    return redirect('detail',pk=job.pk)

@login_required
@require_GET
def profile_download(request,author_id,kind):
    teacher=get_object_or_404(Teacher,author_id=author_id);lo,hi=_period(request)
    snapshot=get_object_or_404(AuthorCache,owner=request.user,teacher=teacher,start_year=lo,end_year=hi)
    if not snapshot.cached_at or kind not in ['xlsx','docx']:raise Http404
    run={'author_id':author_id,'author_name':teacher.name,'start_year':lo,'end_year':hi,
        'source_mode':'cache','created_at':timezone.localtime(snapshot.cached_at).strftime('%d.%m.%Y %H:%M'),
        'source_complete':snapshot.source_complete,'warnings':snapshot.warnings+(['Последняя попытка обновления: '+snapshot.last_error] if snapshot.last_error else [])}
    rows=filter_results(snapshot.results,search_category(request))
    content=make_xlsx(run,rows) if kind=='xlsx' else make_docx(run,rows)
    response=HttpResponse(content,content_type='application/vnd.openxmlformats-officedocument.'+('spreadsheetml.sheet' if kind=='xlsx' else 'wordprocessingml.document'))
    response['Content-Disposition']=f'attachment; filename="profile_{author_id}.{kind}"'
    response['Cache-Control']='no-store'
    return response

@login_required
@require_GET
def detail(request,pk):
    job=owned(request,pk)
    if job.parameters.get('kind') == 'nir_doi':
        return redirect('nir_doi_progress',pk=pk)
    return render(request,'detail.html',context_for(job,search_category(request,job.parameters.get('view_category','all'))))

@login_required
@require_GET
def status(request,pk):
    job=owned(request,pk)
    return JsonResponse({'state':job.state,'stage':job.stage,'processed':job.processed,'total':job.total,
                         'finished':job.state in ['completed','partial','blocked','failed']})

@login_required
@require_GET
def download(request,pk,kind):
    job=owned(request,pk)
    if kind not in ['xlsx','docx'] or job.state not in ['completed','partial'] or 'author_id' not in job.parameters:
        raise Http404
    run={**job.parameters,'created_at':timezone.localtime(job.created_at).strftime('%d.%m.%Y %H:%M'),
         'source_complete':job.source_complete,'warnings':job.warnings}
    rows=filter_results(job.results,search_category(request,job.parameters.get('view_category','all')))
    content=make_xlsx(run,rows) if kind=='xlsx' else make_docx(run,rows)
    mime='application/vnd.openxmlformats-officedocument.'+('spreadsheetml.sheet' if kind=='xlsx' else 'wordprocessingml.document')
    response=HttpResponse(content,content_type=mime)
    response['Content-Disposition']=f'attachment; filename="elibrary_{job.parameters["author_id"]}_{str(job.pk)[:8]}.{kind}"'
    response['Cache-Control']='no-store'
    return response

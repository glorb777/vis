import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO
from unittest.mock import patch
import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from openpyxl import load_workbook
from docx import Document
from elibrary.models import CheckJob
from elibrary.services import process_job,build_payload,list_complete

@pytest.fixture
def user(db):
    return get_user_model().objects.create_user(username='testuser',password='test-password-123')

def data(**kwargs):
    return {'author_id':'384585','start_year':2022,'end_year':2026,'source_mode':'demo','request_key':str(uuid.uuid4()),**kwargs}

def make_job(user,**kwargs):
    p={**data(),'author_name':'Миролюбова Татьяна Васильевна'};p.pop('request_key')
    return CheckJob.objects.create(owner=user,request_key=uuid.uuid4(),parameters=p,payload=build_payload('demo',[],'384585'),**kwargs)

@pytest.mark.django_db
def test_login_start_process_and_both_reports(client,user):
    assert client.get('/').status_code==302
    assert client.login(username='testuser',password='test-password-123')
    response=client.post('/',data());assert response.status_code==302
    job=CheckJob.objects.get();process_job(job);job.refresh_from_db()
    assert job.state=='partial' and not job.source_complete
    assert sum(r['status']=='confirmed' for r in job.results)==1
    target=next(r for r in job.results if r['id']=='82998561')
    assert target['score']==100 and target['author_verified']
    assert all(r['score'] is None for r in job.results if r['id']!='82998561')
    page=client.get(response.url)
    assert page.status_code==200 and 'Результат по доступным данным' in page.content.decode()
    xlsx=client.get(f'/checks/{job.pk}/report/xlsx/');assert xlsx.status_code==200
    workbook=load_workbook(BytesIO(xlsx.content))
    assert workbook['Результаты'].max_row==len(job.results)+1
    assert workbook['Ручная проверка'].max_row==len(job.results)
    docx=client.get(f'/checks/{job.pk}/report/docx/');assert docx.status_code==200
    text='\n'.join(p.text for p in Document(BytesIO(docx.content)).paragraphs)
    assert 'Миролюбова' in text and '82998561' in text and '100 %' in text

@pytest.mark.django_db
def test_reports_and_status_owner_isolation(client,user):
    job=make_job(user);process_job(job)
    assert client.get(f'/checks/{job.pk}/report/xlsx/').status_code==302
    other=get_user_model().objects.create_user(username='other',password='password123')
    client.force_login(other)
    for suffix in ['', 'status/','report/xlsx/','report/docx/']:
        assert client.get(f'/checks/{job.pk}/'+suffix).status_code==404

@pytest.mark.django_db
def test_duplicate_submission_is_idempotent(client,user):
    client.force_login(user);post=data()
    first=client.post('/',post);second=client.post('/',post)
    assert first.url==second.url and CheckJob.objects.count()==1

@pytest.mark.django_db
def test_invalid_period_and_csrf(client,user):
    client.force_login(user)
    assert client.post('/',data(start_year=2026,end_year=2022)).status_code==200
    assert CheckJob.objects.count()==0
    from django.test import Client
    guarded=Client(enforce_csrf_checks=True);guarded.force_login(user)
    assert guarded.post('/',data()).status_code==403

@pytest.mark.django_db
def test_legacy_import_payload_can_still_be_processed(user):
    fixtures=Path(__file__).parent/'fixtures'
    files=[SimpleUploadedFile('list.html',(fixtures/'author_list.html').read_bytes(),content_type='text/html'),
           SimpleUploadedFile('article.html',(fixtures/'article.html').read_bytes(),content_type='text/html')]
    params={**data(source_mode='upload'),'author_name':'Миролюбова Татьяна Васильевна'}
    params.pop('request_key')
    job=CheckJob.objects.create(owner=user,request_key=uuid.uuid4(),parameters=params,
        payload=build_payload('upload',files,'384585'))
    process_job(job);job.refresh_from_db()
    assert next(r for r in job.results if r['id']=='82998561')['score']==100

@pytest.mark.django_db
def test_worker_and_source_failure_are_explicit(user,settings):
    from elibrary.collector import CollectionError
    job=make_job(user);job.parameters['source_mode']='live';job.save()
    with TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
        settings.LOCAL_DIR=Path(folder)
        with patch('elibrary.collector.collect',side_effect=CollectionError('Требуется вход')):
            call_command('process_jobs','--once')
    job.refresh_from_db()
    assert job.state=='blocked' and not job.results and 'Требуется вход' in job.warnings[0]

def test_pagination_requires_all_saved_pages():
    assert not list_complete([{'page':1,'has_next':True}])
    assert not list_complete([{'page':2,'has_next':False}])
    assert list_complete([{'page':1,'has_next':True},{'page':2,'has_next':False}])

from unittest.mock import patch
import uuid
import pytest
from django.contrib.auth import get_user_model
from elibrary.models import Teacher,AuthorCache,CheckJob
from elibrary.services import build_payload
from elibrary.scoring import evaluate_article

@pytest.fixture
def appuser(db):
    return get_user_model().objects.create_user(username='v2user',password='test12345')

def test_demo_cannot_be_used_for_another_author():
    with pytest.raises(ValueError,match='384585'):build_payload('demo',[],'12571')

@pytest.mark.django_db
def test_roster_populates_selection_and_only_excel_upload_is_available(client,appuser):
    Teacher.objects.create(author_id='12571',name='Радионова Марина Владимировна')
    client.force_login(appuser)
    response=client.get('/')
    assert response.status_code==200 and '12571' in response.content.decode()
    assert client.get('/pdf/').status_code==404
    assert client.get('/excel/').status_code==200

@pytest.mark.django_db
def test_profile_refresh_is_post_only_and_reuses_active_job(client,appuser):
    Teacher.objects.create(author_id='12571',name='Радионова Марина Владимировна')
    client.force_login(appuser)
    assert client.get('/authors/12571/refresh/').status_code==405
    first=client.post('/authors/12571/refresh/')
    second=client.post('/authors/12571/refresh/')
    assert first.url==second.url and CheckJob.objects.count()==1
    assert CheckJob.objects.get().parameters['source_mode']=='authenticated'

@pytest.mark.django_db
def test_cached_profile_is_local_and_private_to_owner(client,appuser):
    teacher=Teacher.objects.create(author_id='12571',name='Радионова Марина Владимировна')
    from django.utils import timezone
    AuthorCache.objects.create(owner=appuser,teacher=teacher,start_year=2022,end_year=2026,cached_at=timezone.now(),results=[{'id':'1','title':'Сохранённая статья','status':'confirmed','score':100}])
    client.force_login(appuser)
    with patch('elibrary.collector.collect',side_effect=AssertionError('Should not fetch')):
        response=client.get('/authors/12571/')
    assert 'Сохранённая статья' in response.content.decode()
    other=get_user_model().objects.create_user(username='other-v2')
    client.force_login(other)
    assert 'Сохранённая статья' not in client.get('/authors/12571/').content.decode()
    assert client.get('/authors/12571/report/xlsx/').status_code==404

def test_four_level_scoring_requires_identity_for_100_and_links_organization():
    article={'authors':[{'name':'Иванов И.И.','affiliation_indices':['1'],'author_id':None}],
             'affiliations':[{'index':'1','name':'ПГНИУ'}]}
    assert evaluate_article(article,'123','Иванов Иван Иванович')['score']==50
    article['authors'][0]['author_id']='123'
    assert evaluate_article(article,'123','Иванов Иван Иванович')['score']==100
    article['affiliations'][0]['name']='Другой университет'
    assert evaluate_article(article,'123','Иванов Иван Иванович')['score']==25
    article['affiliations']=[]
    assert evaluate_article(article,'123','Иванов Иван Иванович')['score'] is None

@pytest.mark.django_db
def test_source_login_does_not_echo_password(client,appuser):
    client.force_login(appuser)
    from elibrary.browser_source import BrowserSourceError
    with patch('elibrary.browser_source.BrowserSource') as mock:
        mock.return_value.__enter__.return_value.login.side_effect=BrowserSourceError('Не удалось войти')
        response=client.post('/source/',{'login':'test','password':'sentinel-do-not-echo'})
    assert response.status_code==200
    assert 'sentinel-do-not-echo' not in response.content.decode()

@pytest.mark.django_db
def test_full_card_type_excludes_nonjournal_records(appuser):
    from elibrary.services import process_job
    payload=build_payload('demo',[],'384585')
    payload['articles']['82998561']['publication_type']='other'
    job=CheckJob.objects.create(owner=appuser,request_key=uuid.uuid4(),parameters={'author_id':'384585','author_name':'Миролюбова Татьяна Васильевна','start_year':2022,'end_year':2026,'source_mode':'demo'},payload=payload)
    process_job(job);job.refresh_from_db()
    assert not any(r['id']=='82998561' for r in job.results)
    assert any('не журнальные статьи' in warning for warning in job.warnings)

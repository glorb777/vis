from django.contrib.auth import views as auth_views
from django.urls import path
from django.contrib.staticfiles.views import serve
from elibrary import nir_views, umr_views, views

urlpatterns = [
    path('login/', auth_views.LoginView.as_view(template_name='login.html'), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('', views.home, name='home'),
    path('source/',views.source_access,name='source_access'),
    path('excel/', nir_views.excel_upload, name='excel_upload'),
    path('excel/teachers/', nir_views.excel_upload, {"kind": "teachers"}, name='excel_teachers'),
    path('excel/students/', nir_views.excel_upload, {"kind": "students"}, name='excel_students'),
    path('excel/works/', nir_views.excel_upload, {"kind": "works"}, name='excel_works'),
    path('nir/', nir_views.nir_page, name='nir'),
    path('umr/', umr_views.umr, name='umr'),
    path('nir/download/', nir_views.nir_download, name='nir_download'),
    path('nir/doi/', nir_views.nir_find_doi, name='nir_find_doi'),
    path('nir/doi/<uuid:pk>/', nir_views.nir_doi_progress, name='nir_doi_progress'),
    path('nir/introduction/', nir_views.nir_introduction, name='nir_introduction'),
    path('nir/analyze/', nir_views.nir_analyze, name='nir_analyze'),
    path('nir/apply/', nir_views.nir_apply, name='nir_apply'),
    path('authors/<str:author_id>/',views.profile,name='profile'),
    path('authors/<str:author_id>/refresh/',views.refresh_profile,name='refresh_profile'),
    path('authors/<str:author_id>/report/<str:kind>/',views.profile_download,name='profile_download'),
    path('checks/<uuid:pk>/', views.detail, name='detail'),
    path('checks/<uuid:pk>/status/', views.status, name='status'),
    path('checks/<uuid:pk>/report/<str:kind>/', views.download, name='download'),
    path('static/<path:path>', serve, {'insecure': True}),
]

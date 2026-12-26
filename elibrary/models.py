import uuid
from django.conf import settings
from django.db import models

class CheckJob(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    request_key = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)
    state = models.CharField(max_length=24, default='queued')
    stage = models.CharField(max_length=250, default='Ожидает обработки')
    processed = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField(default=0)
    parameters = models.JSONField(default=dict)
    payload = models.JSONField(default=dict)
    results = models.JSONField(default=list)
    warnings = models.JSONField(default=list)
    source_complete = models.BooleanField(default=False)
    retry_after = models.DateTimeField(null=True,blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['owner', 'request_key'], name='one_submission_per_owner')]

class Teacher(models.Model):
    author_id = models.CharField(primary_key=True, max_length=20)
    name = models.CharField(max_length=250)
    department = models.CharField(max_length=250, blank=True)
    def __str__(self):
        return self.name

class AuthorCache(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE)
    teacher = models.ForeignKey(Teacher,on_delete=models.CASCADE)
    start_year = models.IntegerField()
    end_year = models.IntegerField()
    results = models.JSONField(default=list)
    articles = models.JSONField(default=dict)
    warnings = models.JSONField(default=list)
    source_complete = models.BooleanField(default=False)
    cached_at = models.DateTimeField(null=True,blank=True)
    last_complete_at = models.DateTimeField(null=True,blank=True)
    last_attempt_at = models.DateTimeField(null=True,blank=True)
    last_error = models.TextField(blank=True)
    latest_job = models.ForeignKey(CheckJob,null=True,blank=True,on_delete=models.SET_NULL)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['owner','teacher','start_year','end_year'],name='one_author_cache_per_period')]


class NirStudent(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    year = models.PositiveSmallIntegerField()
    name = models.CharField(max_length=250)
    name_key = models.CharField(max_length=250)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['owner', 'year', 'name_key'], name='nir_student_per_year')]


class NirEntry(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    year = models.PositiveSmallIntegerField()
    source_key = models.CharField(max_length=64)
    category = models.CharField(max_length=32)
    title = models.CharField(max_length=500)
    description = models.TextField(blank=True)
    participants = models.JSONField(default=list)
    source_url = models.URLField(max_length=500, blank=True)
    doi = models.CharField(max_length=500, blank=True)
    role = models.CharField(max_length=250, blank=True)
    degree = models.CharField(max_length=250, blank=True)
    aspirant = models.CharField(max_length=250, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['owner', 'year', 'source_key'], name='nir_entry_per_year')]


class NirDoiMatch(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    work_key = models.CharField(max_length=64)
    doi = models.CharField(max_length=500, blank=True)
    source = models.CharField(max_length=20, blank=True)
    checked_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['owner', 'work_key'], name='nir_doi_per_work')]


class NirApiSettings(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    endpoint = models.URLField(max_length=500)
    model = models.CharField(max_length=120)


class NirIntroduction(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    year = models.PositiveSmallIntegerField()
    author = models.CharField(max_length=20, blank=True)
    lines = models.JSONField(default=list)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['owner', 'year', 'author'], name='nir_intro_per_report')]


class UmrWorkspace(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    files = models.JSONField(default=list)
    records = models.JSONField(default=list)
    periods = models.JSONField(default=dict)
    active_period = models.CharField(max_length=21, blank=True)
    revision = models.PositiveIntegerField(default=0)

import time
import logging
from django.core.management.base import BaseCommand,CommandError
from django.db import close_old_connections
from django.db.models import Q
from django.conf import settings
from django.utils import timezone
from elibrary.models import CheckJob
from elibrary.services import process_job
from elibrary.locking import LocalProcessLock,LocalLockBusy
from elibrary.nir_doi import DOI_JOB, process_doi_job

class Command(BaseCommand):
    help='Последовательная обработка очереди проверок'
    def add_arguments(self,parser):
        parser.add_argument('--once',action='store_true')
    def handle(self,*args,**options):
        try:
            with LocalProcessLock(settings.LOCAL_DIR/'worker.lock'):
                self.run_queue(options)
        except LocalLockBusy:
            raise CommandError('Обработчик очереди уже запущен. Второй экземпляр не требуется.') from None

    def run_queue(self,options):
        # A previous interrupted process must not leave a permanently spinning job.
        CheckJob.objects.filter(state='running').update(state='failed',stage='Обработка прервана перезапуском. Запустите проверку заново.')
        while True:
            close_old_connections()
            job=CheckJob.objects.filter(state='queued').filter(Q(retry_after__isnull=True)|Q(retry_after__lte=timezone.now())).order_by('created_at').first()
            if job:
                claimed=CheckJob.objects.filter(pk=job.pk,state='queued').update(state='running')
                if claimed:
                    is_doi_job = job.parameters.get('kind') == DOI_JOB
                    try:
                        if is_doi_job:
                            process_doi_job(job)
                        else:
                            process_job(job)
                    except Exception:
                        logging.exception('Ошибка обработки задания %s',job.pk)
                        CheckJob.objects.filter(pk=job.pk).update(state='failed',stage='Не удалось обработать данные. Подробности в локальном журнале.')
                        if not is_doi_job:
                            from elibrary.cache import record_failure
                            record_failure(job,'Обновление прервано ошибкой обработки. Прежние сведения сохранены.')
            if options['once']:
                return
            time.sleep(1)

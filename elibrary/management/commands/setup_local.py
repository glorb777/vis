import secrets
from pathlib import Path
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

class Command(BaseCommand):
    help='Создание локальной учётной записи'
    def handle(self,*args,**kwargs):
        usermodel=get_user_model()
        if not usermodel.objects.filter(username='gleb').exists():
            password=secrets.token_urlsafe(12)
            usermodel.objects.create_user(username='gleb',password=password)
            (settings.LOCAL_DIR/'Доступ.txt').write_text(
                'Локальный MVP eLibrary\nАдрес: http://127.0.0.1:8765\nЛогин: gleb\nПароль: '+password+'\n\nЭто учётная запись приложения, а не eLibrary.\n',encoding='utf-8')
        self.stdout.write('Локальная учётная запись готова. Данные находятся в .local/Доступ.txt')

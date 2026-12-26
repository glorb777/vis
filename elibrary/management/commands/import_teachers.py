import json
from pathlib import Path
from django.conf import settings
from django.core.management.base import BaseCommand
from elibrary.models import Teacher
from elibrary.roster import load_roster

class Command(BaseCommand):
    help='Импорт справочника преподавателей из XLSX или подготовленного JSON'
    def add_arguments(self,parser):parser.add_argument('path',nargs='?')
    def handle(self,*args,**options):
        path=Path(options['path']) if options['path'] else settings.BASE_DIR/'data'/'teachers.json'
        if not path.exists():
            if not options['path']:
                Teacher.objects.get_or_create(author_id='384585',defaults={'name':'Миролюбова Татьяна Васильевна'})
            self.stdout.write('Справочник не найден; существующие авторы сохранены.');return
        records=json.loads(path.read_text(encoding='utf-8')) if path.suffix=='.json' else load_roster(path)
        for r in records:
            save_teacher=Teacher.objects.get_or_create if not options['path'] else Teacher.objects.update_or_create
            save_teacher(author_id=r['author_id'],defaults={'name':r['name'],'department':r.get('department','')})
        if path.suffix!='.json':
            out=settings.BASE_DIR/'data'/'teachers.json'
            out.write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
        Teacher.objects.get_or_create(author_id='384585',defaults={'name':'Миролюбова Татьяна Васильевна'})
        self.stdout.write(f'Импортировано преподавателей с AuthorID: {len(records)}')

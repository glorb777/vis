import uuid
from datetime import date
from django import forms
from .models import Teacher

class CheckForm(forms.Form):
    author_id = forms.ChoiceField(label='Автор', choices=[('384585','Миролюбова Татьяна Васильевна · AuthorID 384585')])
    start_year = forms.IntegerField(label='С года', initial=2022)
    end_year = forms.IntegerField(label='По год', initial=2026)
    source_mode = forms.ChoiceField(label='Источник данных', choices=[
        ('demo','Сохранённый пример — ваши страницы'),
        ('live','Попробовать сбор из eLibrary без авторизации'),
        ('authenticated','Собрать через подключённый аккаунт eLibrary'),
    ])
    request_key = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        year = date.today().year
        self.fields['start_year'].initial = year - 4
        self.fields['end_year'].initial = year
        self.fields['source_mode'].initial = 'authenticated'
        choices=list(Teacher.objects.order_by('name').values_list('author_id','name'))
        if choices:
            self.fields['author_id'].choices=[(aid,f'{name} · AuthorID {aid}') for aid,name in choices]

    def clean(self):
        data=super().clean()
        current=date.today().year
        lo,hi=data.get('start_year'),data.get('end_year')
        if lo is not None and hi is not None and not current-4 <= lo <= hi <= current:
            raise forms.ValidationError(f'Выберите годы от {current-4} до {current}; начальный год не позже конечного.')
        return data

class SourceLoginForm(forms.Form):
    login=forms.CharField(label='Логин eLibrary',max_length=150)
    password=forms.CharField(label='Пароль eLibrary',widget=forms.PasswordInput)

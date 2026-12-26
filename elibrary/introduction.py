import json
import os
import re
from urllib.parse import urlsplit, urlunsplit

import httpx
from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

from .deepseek import api_key

DEFAULT_ENDPOINT = "https://api.deepseek.com/chat/completions"
ENDPOINT_PATH = "/chat/completions"
LINE_LIMIT = 72


class IntroductionForm(forms.Form):
    endpoint = forms.CharField(label="Адрес API нейросети", max_length=500,
                               widget=forms.TextInput(attrs={"inputmode": "url", "placeholder": DEFAULT_ENDPOINT}))
    model = forms.CharField(label="Название модели", max_length=120)
    key = forms.CharField(label="Ключ API", required=False, max_length=1024,
                          widget=forms.PasswordInput(attrs={"autocomplete": "off"}))

    def clean_endpoint(self):
        raw = self.cleaned_data["endpoint"]
        message = "Укажите HTTPS-адрес API. Для локального API подходит HTTP на localhost."
        try:
            URLValidator(schemes=["https", "http"])(raw)
            url = urlsplit(raw)
            port = url.port
        except (ValidationError, ValueError) as exc:
            raise ValidationError(message) from exc
        if url.username is not None or url.password is not None or url.query or url.fragment:
            raise ValidationError("В адресе API допустимы только хост, порт и путь. Введите ключ в отдельное поле.")
        if url.scheme == "http" and url.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValidationError(message)
        if port == 0:
            raise ValidationError(message)
        path = url.path.rstrip("/")
        if not path.endswith(ENDPOINT_PATH):
            path += ENDPOINT_PATH
        endpoint = urlunsplit(url._replace(path=path))
        if len(endpoint) > 500:
            raise ValidationError("Адрес API слишком длинный.")
        return endpoint

    def clean_key(self):
        key = self.cleaned_data["key"]
        if key and not (key.isascii() and key.isprintable() and not any(c.isspace() for c in key)):
            raise ValidationError("Введите ключ API без пробелов и переносов.")
        return key


def default_settings():
    return {"endpoint": DEFAULT_ENDPOINT, "model": os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")}


def generate_introduction(endpoint, model, key, summary):
    url = urlsplit(endpoint)
    deepseek = url.scheme == "https" and url.hostname == "api.deepseek.com" and url.port in {None, 443}
    if deepseek:
        key = key or api_key()
        if not key:
            raise ValueError("Введите ключ DeepSeek для генерации введения.")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": (
                "Напиши введение к годовому отчёту о научно-исследовательской работе кафедры. "
                f"Верни ровно три строки на русском, каждая не длиннее {LINE_LIMIT} символов. "
                "В каждой строке одно законченное предложение. Без заголовка, нумерации и Markdown. "
                "Используй только факты из переданной сводки. Нулевые значения можно не упоминать."
            )},
            {"role": "user", "content": json.dumps(summary, ensure_ascii=False)},
        ],
        "max_tokens": 300,
        "stream": False,
    }
    if deepseek:
        body["thinking"] = {"type": "disabled"}
    try:
        response = httpx.post(endpoint, headers=headers, json=body, timeout=35, follow_redirects=False)
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        if not isinstance(content, str):
            raise ValueError("Expected text")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {401, 403}:
            raise ValueError("API отклонил запрос. Проверьте ключ и доступ к модели.") from exc
        raise ValueError(f"API вернул HTTP {exc.response.status_code}. Проверьте адрес и модель.") from exc
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValueError("Не удалось получить текст от API. Проверьте адрес и модель.") from exc
    lines = [re.sub(r"^(?:[-•]\s+|\d+[.)]\s*)", "", line.strip()) for line in content.strip().splitlines() if line.strip()]
    if len(lines) != 3 or any(not line or len(line) > LINE_LIMIT or not line.isprintable() for line in lines):
        raise ValueError("API должен вернуть три короткие строки. Попробуйте сгенерировать введение ещё раз.")
    return lines

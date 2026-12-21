# prod_order

Backend сервиса автоматизации закупок для розничной сети (Django REST Framework) - дипломный проект.

## Запуск

1. Создайте `.env` в корне проекта (см. пример ниже).
2. `docker-compose up -d --build`
3. `docker-compose exec web python manage.py createsuperuser`
4. API доступен на `http://localhost:8000/api/`


## .env

```
POSTGRES_USER=postgres
POSTGRES_PASSWORD=secret
POSTGRES_DB=prod_order_db
POSTGRES_HOST=db
POSTGRES_PORT=5432

DJANGO_SECRET_KEY=change-me
DJANGO_DEBUG=True
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,web

EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
EMAIL_HOST=smtp.example.com
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=
EMAIL_HOST_PASSWORD=
DEFAULT_FROM_EMAIL=noreply@prodorder.local
ADMIN_ORDER_EMAIL=admin@prodorder.local
```

### Настройка почты

Параметры задаются через `.env` в примере используется `console.EmailBackend`: письма печатаются в лог
контейнера `web` и не уходят наружу — удобно для проверки.

Чтобы отправлять реальные письма, надо заменить `EMAIL_BACKEND` на
`django.core.mail.backends.smtp.EmailBackend` и указать данные SMTP-сервера
в `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`.

## Проверка

`python scripts/smoke_test.py` — сквозной тест (19 шагов).
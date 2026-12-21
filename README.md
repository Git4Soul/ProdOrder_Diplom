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
```

## Проверка

`python scripts/smoke_test.py` — сквозной тест (18 шагов).
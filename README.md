# prod_order

Backend сервиса автоматизации закупок для розничной сети (Django REST Framework) — дипломный проект.

## Запуск

1. Создайте `.env` в корне проекта (см. пример ниже).
2. `docker-compose up -d --build`
3. `docker-compose exec web python manage.py createsuperuser`
4. API доступен на `http://localhost:8000/api/`

Миграции применяются автоматически при старте контейнера `web` (`migrate` в `command`).

## Структура проекта

```
backend/            # приложение: модели, сериализаторы, views, admin, emails, tokens
prod_order/         # настройки Django
scripts/            # smoke_test.py
shop1.yaml          # пример прайса для импорта
Dockerfile
docker-compose.yml
requirements.txt
manage.py
```

### Настройка почты

Параметры задаются через `.env`. В примере используется `console.EmailBackend`:
письма печатаются в лог контейнера `web` (`docker-compose logs web`) и не уходят
наружу — удобно для проверки.

Чтобы отправлять реальные письма, замените `EMAIL_BACKEND` на
`django.core.mail.backends.smtp.EmailBackend` и укажите данные SMTP-сервера
в `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`.

## API endpoints

Базовый URL: `http://localhost:8000/api/`

### Пользователь

| Метод | Эндпоинт | Назначение |
|---|---|---|
| POST | `/user/register` | Регистрация (письмо с подтверждением) |
| POST/GET | `/user/register/confirm` | Подтверждение регистрации по `uid` и `token` |
| POST | `/user/login` | Вход по email и паролю, возвращает токен |
| POST | `/user/password_reset` | Запрос сброса пароля |
| POST | `/user/password_reset/confirm` | Подтверждение сброса пароля |
| GET/POST | `/user/details` | Профиль |
| GET/POST/PUT/DELETE | `/user/contact` | Контакты (адреса доставки) |

### Каталог

| Метод | Эндпоинт | Назначение |
|---|---|---|
| GET | `/categories` | Список категорий |
| GET | `/shops` | Список активных магазинов |
| GET | `/products` | Каталог: `shop_id`, `category_id`, `search` |

### Корзина и заказы

| Метод | Эндпоинт | Назначение |
|---|---|---|
| GET/POST/PUT/DELETE | `/basket` | Корзина |
| GET/POST | `/order` | Список заказов / оформление |

### Поставщик

| Метод | Эндпоинт | Назначение |
|---|---|---|
| POST | `/partner/update` | Импорт прайса из YAML по URL |
| GET | `/partner/export` | Экспорт прайса в YAML |
| GET/POST | `/partner/state` | Статус приёма заказов |
| GET | `/partner/orders` | Заказы с товарами поставщика |

## Подтверждение регистрации

При `POST /api/user/register` пользователь создаётся с `is_active=False`,
а на email отправляется письмо со ссылкой вида:

```
http://localhost:8000/api/user/register/confirm?uid=<uid>&token=<token>
```

Активация возможна двумя способами:

- `GET /api/user/register/confirm?uid=...&token=...` — открыть ссылку из письма;
- `POST /api/user/register/confirm` с JSON `{"uid": "...", "token": "..."}`.

До подтверждения вход через `/api/user/login` возвращает `403`.
Токен одноразовый: после активации повторное использование отклоняется.

## Экспорт прайса поставщиком

```
GET /api/partner/export
```

Требуется `Authorization: Token <token>` и `type='shop'`.

Ответ:

- `Content-Type: application/yaml`
- `Content-Disposition: attachment; filename="shop_<id>_export.yaml"`
- структура совместима с `shop1.yaml` (`shop`, `categories`, `goods`)

Экспортированный YAML можно повторно загрузить через `POST /api/partner/update`,
если он доступен по URL.

## Админка заказов

В Django-админке (`http://localhost:8000/admin/`) для модели **Заказы** доступны действия:

- Подтвердить заказ (`confirmed`)
- Собрать заказ (`assembled`)
- Отправить заказ (`sent`)
- Доставить заказ (`delivered`)
- Отменить заказ (`canceled`)

При смене статуса клиенту отправляется письмо с новым статусом
(`send_order_status_notification` в `backend/emails.py`).
В списке заказов отображается сумма (`total_display`).

## Проверка

`python scripts/smoke_test.py` — сквозной тест, включая:

- регистрацию с подтверждением по email (аккаунт неактивен до подтверждения);
- импорт и экспорт прайса поставщиком;
- каталог с фильтрацией (`shop_id`, `category_id`) и поиском (`search`);
- корзину, оформление заказа, проверку `total`;
- email-уведомления (накладная администратору и подтверждение клиенту);
- смену статуса заказа администратором и письмо клиенту;
- управление статусом приёма заказов поставщиком.

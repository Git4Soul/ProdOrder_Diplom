# prod_order

Backend сервиса автоматизации закупок для розничной сети (Django REST Framework) — дипломный проект.

## Запуск

1. Создайте `.env` в корне проекта (см. пример ниже).
2. `docker-compose up -d --build`
3. `docker-compose exec web python manage.py createsuperuser`
4. API доступен на `http://localhost:8000/api/`

Миграции применяются автоматически при старте контейнера `web` (`migrate` в `command`).

### .env

```
POSTGRES_USER=postgres
POSTGRES_PASSWORD=secret
POSTGRES_DB=prod_order_db
POSTGRES_HOST=db
POSTGRES_PORT=5432

DJANGO_SECRET_KEY=change-me
DJANGO_DEBUG=True
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,web

EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.example.com
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_USE_SSL=False
EMAIL_HOST_USER=your_email@example.com
EMAIL_HOST_PASSWORD=your_password_or_app_token
DEFAULT_FROM_EMAIL=noreply@prodorder.local
ADMIN_ORDER_EMAIL=admin@prodorder.local

CELERY_BROKER_URL=redis://redis:6379/0
CELERY_RESULT_BACKEND=redis://redis:6379/0
```

### Настройка почты

Параметры задаются через `.env`. По умолчанию используется `smtp.EmailBackend` —
письма уходят на реальный SMTP-сервер.

Пример настроек для Gmail:

```
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.gmail.com
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=your_email@gmail.com
EMAIL_HOST_PASSWORD=your_app_password
DEFAULT_FROM_EMAIL=your_email@gmail.com
ADMIN_ORDER_EMAIL=admin@example.com
```

> Для Gmail нужен app password (не обычный пароль).

Если нужно только проверить логику без реальной отправки — временно замените
`EMAIL_BACKEND` на `django.core.mail.backends.console.EmailBackend`:
письма будут печататься в лог контейнера `worker`.

## Структура проекта

```
backend/ # модели, сериализаторы, views, admin, emails, tokens, tasks, services
prod_order/ # настройки Django, celery.py
scripts/ # smoke_test.py
shop1.yaml # пример прайса для импорта
prod_order.postman_collection.json # коллекция Postman (сценарий покупателя)
prod_order.postman_environment.json # environment для коллекции
Dockerfile
docker-compose.yml
requirements.txt
manage.py
```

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

## Админка магазинов

В `ShopAdmin` доступно действие **«Запустить импорт прайса (Celery)»** —
ставит задачу `do_import` для выбранных магазинов. Если у магазина не заполнен
`url`, выводится предупреждение.

## Celery и асинхронные задачи

Отправка писем вынесена в фоновые задачи Celery:

- `send_registration_confirmation_task` — письмо с подтверждением регистрации;
- `send_order_to_admin_task` — накладная администратору;
- `send_order_confirmation_to_client_task` — подтверждение клиенту;
- `send_order_status_notification_task` — уведомление о смене статуса заказа.

Так же в задачи вынесен импорт из YAML:

- `do_import` — импорт прайса поставщика из YAML (запускается из админки);

## Проверка

### Тесты

`python scripts/smoke_test.py` — сквозной тест, включая:

- регистрацию с подтверждением по email (токен генерируется напрямую);
- импорт прайса (синхронный через API и асинхронный через Celery `do_import`);
- экспорт прайса поставщиком;
- каталог с фильтрацией и поиском;
- корзину, оформление заказа, проверку `total`;
- проверку выполнения Celery-задач отправки писем в логах `worker`;
- смену статуса заказа администратором и проверку задачи уведомления;
- управление статусом приёма заказов поставщиком.

При `smtp.EmailBackend` письма не печатаются в лог, поэтому шаги проверки писем
адаптированы: проверяется факт выполнения Celery-задач в логах `worker`
(`send_order_to_admin_task`, `send_order_confirmation_to_client_task`,
`send_order_status_notification_task`), а не содержимое писем.

### Коллекция Postman

`prod_order.postman_collection.json` — коллекция запросов для проверки API
(сценарий покупателя: регистрация → подтверждение → логин → контакт → каталог →
поиск → корзина → заказ → список заказов → сброс пароля).

### Запуск коллекции

1. **Импортируйте коллекцию:**
   - Postman → **File → Import** → выберите `prod_order.postman_collection.json`.
   - Коллекция появится в левой панели: **Collections → prod_order API (buyer)**.

2. **Импортируйте environment:**
   - Postman → **File → Import** → выберите `prod_order.postman_environment.json`.
   - В правом верхнем углу Postman выберите environment **«prod_order local»**
     из выпадающего списка.

3. **Проверьте переменные environment:**
   - `base_url` = `http://localhost:8000/api` (обязательно с `/api`).
   - `buyer_email` = `buyer_postman@example.com`.
   - `buyer_password` = `secret123`.
   - Остальные (`buyer_token`, `uid`, `confirm_token`, `contact_id`,
     `basket_id`, `order_id`, `first_product_info_id`) заполняются автоматически
     по ходу выполнения шагов.

4. **Заполните `uid` и `confirm_token` для шага 2** (см. ниже).

5. **Запускайте шаги по порядку** (сверху вниз):
   1. Регистрация покупателя
   2. Подтверждение регистрации (POST)
   3. Логин покупателя
   4. Создание контакта
   5. Каталог товаров
   6. Поиск в каталоге
   7. Добавление в корзину
   8. Просмотр корзины
   9. Оформление заказа
   10. Список заказов покупателя
   11. Запрос сброса пароля

### Получение `uid` и `confirm_token` для шага 2

Шаг **2. Подтверждение регистрации (POST)** использует переменные `uid` и
`confirm_token`. Заполните их в environment «prod_order local» перед запуском:

```powershell
docker-compose exec web python manage.py shell -c "from backend.models import User; from backend.tokens import account_activation_token; from django.utils.http import urlsafe_base64_encode; from django.utils.encoding import force_bytes; u = User.objects.get(email='buyer_postman@example.com'); print('uid=' + urlsafe_base64_encode(force_bytes(u.pk))); print('token=' + account_activation_token.make_token(u))"
```

Скопируйте значения в переменные environment:
- `uid` = значение после `uid=`
- `confirm_token` = значение после `token=`
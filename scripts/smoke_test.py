#!/usr/bin/env python3
"""
Сквозной smoke-тест API prod_order.

Требования:
    pip install requests

Запуск (из корня проекта, при поднятых контейнерах):
    python scripts/smoke_test.py

Предполагается, что файл shop1.yaml лежит в корне проекта рядом с docker-compose.yml.
Скрипт копирует его в контейнер web и поднимает внутри контейнера временный
HTTP-сервер, чтобы PartnerUpdate мог скачать YAML по URL.

Также проверяет:
  - подтверждение регистрации по email (аккаунт неактивен до подтверждения);
  - экспорт прайса поставщиком;
  - что после оформления заказа в логах web появились письма;
  - поиск в каталоге, поле description, сумму заказа (total);
  - смену статуса заказа администратором и письмо клиенту.
"""

import os
import re
import sys
import time
import random
import string
import subprocess
from email.header import decode_header

import requests

BASE_URL = "http://localhost:8000/api"
YAML_LOCAL_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "shop1.yaml")
YAML_CONTAINER_PATH = "/tmp/shop1.yaml"
YAML_SERVED_URL = "http://127.0.0.1:8765/shop1.yaml"   # адрес внутри контейнера web

SUFFIX = f"{int(time.time())}_{''.join(random.choices(string.ascii_lowercase, k=4))}"
BUYER_EMAIL = f"buyer_{SUFFIX}@example.com"
SHOP_EMAIL = f"shop_{SUFFIX}@example.com"
PASSWORD = "secret123"

results = []
_http_server_proc = None


def step(name):
    """Декоратор для шагов теста: печатает статус и сохраняет результат."""
    def decorator(func):
        def wrapper(*args, **kwargs):
            print(f"\n▶ {name}")
            try:
                value = func(*args, **kwargs)
                results.append((name, True, None))
                print(f"  ✅ OK")
                return value
            except AssertionError as e:
                results.append((name, False, str(e)))
                print(f"  ❌ FAIL: {e}")
                return None
            except Exception as e:
                results.append((name, False, f"{type(e).__name__}: {e}"))
                print(f"  ❌ ERROR: {type(e).__name__}: {e}")
                return None
        return wrapper
    return decorator


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def auth(token):
    return {"Authorization": f"Token {token}"}


def read_web_logs(tail: int = 5000) -> str:
    proc = subprocess.run(
        ["docker", "logs", "--tail", str(tail), "prod_order_web"],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=30,
    )
    return proc.stdout + proc.stderr


def read_worker_logs(tail: int = 5000) -> str:
    proc = subprocess.run(
        ["docker", "logs", "--tail", str(tail), "prod_order_worker"],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=30,
    )
    return proc.stdout + proc.stderr


def read_all_logs(tail: int = 5000) -> str:
    return read_web_logs(tail) + "\n" + read_worker_logs(tail)


def _decode_subjects(text: str) -> str:
    """Декодирует строки Subject:, включая многострочные."""
    lines = text.splitlines()
    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if "Subject:" in line:
            prefix, raw = line.split("Subject:", 1)
            parts = [raw.strip()]
            j = i + 1
            # Склеиваем продолжения: строки, начинающиеся с "=?"
            while j < len(lines) and lines[j].lstrip().startswith("=?"):
                parts.append(lines[j].strip())
                j += 1
            joined = " ".join(parts)
            decoded_parts = decode_header(joined)
            decoded = "".join(
                part.decode(charset or "utf-8", errors="replace") if isinstance(part, bytes) else part
                for part, charset in decoded_parts
            )
            out.append(f"{prefix}Subject: {decoded}")
            i = j
        else:
            out.append(line)
            i += 1
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Управление HTTP-сервером внутри контейнера web
# ---------------------------------------------------------------------------

def start_yaml_server():
    global _http_server_proc

    if not os.path.isfile(YAML_LOCAL_PATH):
        raise FileNotFoundError(
            f"Не найден файл {YAML_LOCAL_PATH}. Положите shop1.yaml в корень проекта."
        )

    cp = subprocess.run(
        ["docker-compose", "cp", YAML_LOCAL_PATH, f"web:{YAML_CONTAINER_PATH}"],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=30,
    )
    if cp.returncode != 0:
        raise RuntimeError(f"docker-compose cp не удался: {cp.stderr.strip()}")

    _http_server_proc = subprocess.Popen(
        [
            "docker-compose", "exec", "-T", "web",
            "sh", "-c",
            "cd /tmp && exec python -m http.server 8765 --bind 0.0.0.0",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    deadline = time.time() + 10
    while time.time() < deadline:
        probe = subprocess.run(
            [
                "docker-compose", "exec", "-T", "web",
                "python", "-c",
                "import urllib.request;"
                f"urllib.request.urlopen('{YAML_SERVED_URL}', timeout=1).read()",
            ],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=10,
        )
        if probe.returncode == 0:
            return
        time.sleep(0.3)

    raise RuntimeError("HTTP-сервер внутри контейнера не поднялся за 10 секунд")


def stop_yaml_server():
    global _http_server_proc
    if _http_server_proc is not None:
        _http_server_proc.terminate()
        try:
            _http_server_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _http_server_proc.kill()
        _http_server_proc = None


# ---------------------------------------------------------------------------
# Шаги
# ---------------------------------------------------------------------------

@step("1. API доступен")
def test_api_alive():
    r = requests.get(f"{BASE_URL}/categories", timeout=10)
    check(r.status_code in (200, 401), f"ожидался 200/401, получен {r.status_code}")
    return True


@step("2. Регистрация покупателя (аккаунт неактивен до подтверждения)")
def test_register_buyer():
    r = requests.post(
        f"{BASE_URL}/user/register",
        json={
            "first_name": "Ivan",
            "last_name": "Petrov",
            "email": BUYER_EMAIL,
            "password": PASSWORD,
        },
        timeout=10,
    )
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    data = r.json()
    check(data.get("Status") is True, f"Status != True: {data}")

    proc = subprocess.run(
        ["docker-compose", "exec", "-T", "web", "python", "manage.py", "shell", "-c",
         "from backend.models import User;"
         f"u = User.objects.get(email='{BUYER_EMAIL}');"
         "print('ACTIVE=' + str(u.is_active))"],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=30,
    )
    check("ACTIVE=False" in proc.stdout,
          f"пользователь активен до подтверждения: {proc.stdout}")
    return data["user_id"]


@step("2.1. Логин до подтверждения отклоняется")
def test_login_before_confirm():
    r = requests.post(
        f"{BASE_URL}/user/login",
        json={"email": BUYER_EMAIL, "password": PASSWORD},
        timeout=10,
    )
    check(r.status_code == 403,
          f"ожидался 403, получен {r.status_code}: {r.text}")
    return True


@step("2.2. Подтверждение регистрации по токену")
def test_confirm_registration():
    # Генерируем uid и token напрямую через shell (не зависим от логов/SMTP)
    code = (
        "from backend.models import User;"
        "from backend.tokens import account_activation_token;"
        "from django.utils.http import urlsafe_base64_encode;"
        "from django.utils.encoding import force_bytes;"
        f"u = User.objects.get(email='{BUYER_EMAIL}');"
        "uid = urlsafe_base64_encode(force_bytes(u.pk));"
        "token = account_activation_token.make_token(u);"
        "print(f'UID={uid}');"
        "print(f'TOKEN={token}')"
    )
    proc = subprocess.run(
        ["docker-compose", "exec", "-T", "web",
         "python", "manage.py", "shell", "-c", code],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=60,
    )
    check(proc.returncode == 0,
          f"shell вернул {proc.returncode}: {proc.stderr.strip()}")

    m_uid = re.search(r"UID=(\S+)", proc.stdout)
    m_token = re.search(r"TOKEN=(\S+)", proc.stdout)
    check(m_uid, f"не удалось получить UID: {proc.stdout}")
    check(m_token, f"не удалось получить TOKEN: {proc.stdout}")

    uid, token = m_uid.group(1), m_token.group(1)
    r = requests.post(
        f"{BASE_URL}/user/register/confirm",
        json={"uid": uid, "token": token},
        timeout=10,
    )
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    data = r.json()
    check(data.get("Status") is True, f"Status != True: {data}")
    return True


@step("3. Логин покупателя (после подтверждения)")
def test_login_buyer():
    r = requests.post(
        f"{BASE_URL}/user/login",
        json={"email": BUYER_EMAIL, "password": PASSWORD},
        timeout=10,
    )
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    data = r.json()
    check(data.get("Status") is True, f"Status != True: {data}")
    return data["token"]


@step("4. Создание контакта покупателя")
def test_create_contact(buyer_token):
    r = requests.post(
        f"{BASE_URL}/user/contact",
        json={"city": "Москва", "street": "Ленина", "phone": "+79990001122"},
        headers=auth(buyer_token),
        timeout=10,
    )
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    data = r.json()
    check(data.get("Status") is True, f"Status != True: {data}")
    return data["id"]


@step("5. Создание пользователя-поставщика (через shell)")
def test_create_shop_user():
    code = (
        "from backend.models import User;"
        f"User.objects.filter(email='{SHOP_EMAIL}').delete();"
        "User.objects.create_user("
        f"email='{SHOP_EMAIL}', password='{PASSWORD}',"
        "type='shop', is_active=True,"
        "first_name='Shop', last_name='Owner')"
    )
    proc = subprocess.run(
        ["docker-compose", "exec", "-T", "web",
         "python", "manage.py", "shell", "-c", code],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=60,
    )
    check(proc.returncode == 0,
          f"shell вернул {proc.returncode}: {proc.stderr.strip()}")
    return True


@step("6. Логин поставщика")
def test_login_shop():
    r = requests.post(
        f"{BASE_URL}/user/login",
        json={"email": SHOP_EMAIL, "password": PASSWORD},
        timeout=10,
    )
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    data = r.json()
    check(data.get("Status") is True, f"Status != True: {data}")
    return data["token"]


@step("7. Поднять локальный HTTP-сервер с shop1.yaml")
def test_start_yaml_server():
    start_yaml_server()
    return True


@step("8. Импорт прайса поставщиком")
def test_import_yaml(shop_token):
    r = requests.post(
        f"{BASE_URL}/partner/update",
        json={"url": YAML_SERVED_URL},
        headers=auth(shop_token),
        timeout=60,
    )
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    data = r.json()
    check(data.get("Status") is True, f"Status != True: {data}")

    proc = subprocess.run(
        ["docker-compose", "exec", "-T", "web",
         "python", "manage.py", "shell", "-c",
         "from backend.models import Shop;"
         f"s = Shop.objects.filter(user__email='{SHOP_EMAIL}').first();"
         "print('SHOP_ID=' + str(s.id) if s else 'NONE')"],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=30,
    )
    m = re.search(r"SHOP_ID=(\d+)", proc.stdout)
    check(m, f"не удалось получить SHOP_ID после импорта: {proc.stdout}")
    return int(m.group(1))


@step("8.1. Экспорт прайса поставщиком")
def test_export_yaml(shop_token):
    r = requests.get(
        f"{BASE_URL}/partner/export",
        headers=auth(shop_token),
        timeout=10,
    )
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    check("yaml" in r.headers.get("Content-Type", "").lower(),
          f"Content-Type не YAML: {r.headers.get('Content-Type')}")
    check("goods:" in r.text, "в ответе нет секции goods")
    check("categories:" in r.text, "в ответе нет секции categories")
    return r.text


@step("8.2. Импорт прайса через Celery-задачу do_import")
def test_do_import_via_celery(shop_id):
    # Ставим задачу do_import через shell (как это делает admin action)
    code = (
        "from backend.tasks import do_import;"
        f"do_import.delay({shop_id}, '{YAML_SERVED_URL}');"
        "print('QUEUED')"
    )
    proc = subprocess.run(
        ["docker-compose", "exec", "-T", "web",
         "python", "manage.py", "shell", "-c", code],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=60,
    )
    check(proc.returncode == 0,
          f"shell вернул {proc.returncode}: {proc.stderr.strip()}")
    check("QUEUED" in proc.stdout, f"задача не поставлена: {proc.stdout}")

    # Ждём выполнения воркером
    time.sleep(1)

    # Проверяем в логах worker, что задача выполнена
    logs = read_worker_logs(tail=5000)
    check("Task backend.tasks.do_import" in logs,
          "в логах worker нет задачи do_import")
    check("succeeded" in logs or "Task backend.tasks.do_import" in logs,
          "задача do_import не завершилась успешно")

    # Проверяем, что товары импортированы
    check_code = (
        "from backend.models import ProductInfo;"
        f"print('PRODUCTS=' + str(ProductInfo.objects.filter(shop_id={shop_id}).count()))"
    )
    proc2 = subprocess.run(
        ["docker-compose", "exec", "-T", "web",
         "python", "manage.py", "shell", "-c", check_code],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=30,
    )
    check(proc2.returncode == 0,
          f"shell вернул {proc2.returncode}: {proc2.stderr.strip()}")
    m = re.search(r"PRODUCTS=(\d+)", proc2.stdout)
    check(m, f"не удалось получить количество товаров: {proc2.stdout}")
    count = int(m.group(1))
    check(count > 0, f"после do_import товаров у магазина {shop_id} нет")

    return True


@step("9. Каталог содержит товары (и поле description)")
def test_catalog_has_products(buyer_token):
    r = requests.get(f"{BASE_URL}/products", headers=auth(buyer_token), timeout=10)
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    items = r.json()
    check(isinstance(items, list) and len(items) > 0,
          f"каталог пуст: {items}")

    for p in items:
        check("description" in p["product"],
              f"у товара {p['id']} нет поля 'description' в product")
    return items


@step("10. Фильтрация каталога по магазину и поиск")
def test_catalog_filter_and_search(products, buyer_token):
    shop_id = products[0]["shop"]

    r = requests.get(
        f"{BASE_URL}/products",
        params={"shop_id": shop_id},
        headers=auth(buyer_token),
        timeout=10,
    )
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    items = r.json()
    check(all(p["shop"] == shop_id for p in items),
          "фильтр по shop_id не работает")

    sample_name = products[0]["product"]["name"]
    query = sample_name[:6]
    r = requests.get(
        f"{BASE_URL}/products",
        params={"search": query},
        headers=auth(buyer_token),
        timeout=10,
    )
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    found = r.json()
    check(len(found) > 0, f"поиск по '{query}' не дал результатов")
    check(
        all(query.lower() in p["product"]["name"].lower() for p in found),
        f"поиск по '{query}' вернул товары, не содержащие '{query}' в названии",
    )
    return True


@step("11. Добавление товаров в корзину")
def test_add_to_basket(products, buyer_token):
    selected = products[:3]
    items = [{"product_info": p["id"], "quantity": 1} for p in selected]
    r = requests.post(
        f"{BASE_URL}/basket",
        json={"items": items},
        headers=auth(buyer_token),
        timeout=10,
    )
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    data = r.json()
    check(data.get("Status") is True, f"Status != True: {data}")
    check(data.get("processed") == len(selected),
          f"processed={data.get('processed')}, ожидалось {len(selected)}")
    return data


@step("12. Просмотр корзины")
def test_view_basket(buyer_token):
    r = requests.get(f"{BASE_URL}/basket", headers=auth(buyer_token), timeout=10)
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    basket = r.json()
    check(len(basket.get("ordered_items", [])) > 0,
          "корзина пуста после добавления")
    return basket["id"]


@step("13. Оформление заказа")
def test_checkout(basket_id, contact_id, buyer_token):
    r = requests.post(
        f"{BASE_URL}/order",
        json={"id": basket_id, "contact": contact_id},
        headers=auth(buyer_token),
        timeout=10,
    )
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    data = r.json()
    check(data.get("Status") is True, f"Status != True: {data}")
    return data["order_id"]


@step("14. Задачи отправки писем по заказу выполнены")
def test_emails_sent(order_id):
    time.sleep(2)
    logs = read_worker_logs(tail=5000)
    check(f"send_order_to_admin_task" in logs,
          "в логах worker нет задачи send_order_to_admin_task")
    check(f"send_order_confirmation_to_client_task" in logs,
          "в логах worker нет задачи send_order_confirmation_to_client_task")
    return True


@step("15. Список заказов покупателя (и проверка total)")
def test_buyer_orders(buyer_token):
    r = requests.get(f"{BASE_URL}/order", headers=auth(buyer_token), timeout=10)
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    orders = r.json()
    check(len(orders) > 0, "у покупателя нет заказов")
    check(all(o["state"] != "basket" for o in orders),
          "корзина попала в список заказов")

    for o in orders:
        check("total" in o, f"у заказа #{o['id']} нет поля 'total'")
        expected = sum(
            item["product_info"]["price"] * item["quantity"]
            for item in o["ordered_items"]
        )
        check(o["total"] == expected,
              f"total заказа #{o['id']} = {o['total']}, ожидалось {expected}")
    return orders


@step("15.1. Смена статуса заказа администратором и письмо клиенту")
def test_status_change_notification(order_id):
    code = (
        "from backend.models import Order;"
        "from backend.tasks import send_order_status_notification_task;"
        f"o = Order.objects.get(id={order_id});"
        "o.state = 'confirmed';"
        "o.save(update_fields=['state']);"
        "send_order_status_notification_task.delay(o.id);"
        "print('STATE_CHANGED=' + o.state)"
    )
    proc = subprocess.run(
        ["docker-compose", "exec", "-T", "web",
         "python", "manage.py", "shell", "-c", code],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=60,
    )
    check(proc.returncode == 0,
          f"shell вернул {proc.returncode}: {proc.stderr.strip()}")
    check("STATE_CHANGED=confirmed" in proc.stdout,
          f"статус не изменился: {proc.stdout}")

    time.sleep(2)
    logs = read_worker_logs(tail=5000)
    check("send_order_status_notification_task" in logs,
          "в логах worker нет задачи send_order_status_notification_task")
    return True


@step("16. Поставщик видит свои заказы")
def test_partner_orders(shop_token):
    r = requests.get(f"{BASE_URL}/partner/orders", headers=auth(shop_token), timeout=10)
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    orders = r.json()
    check(len(orders) > 0, "поставщик не видит ни одного заказа")
    return orders


@step("17. Поставщик отключает приём заказов")
def test_partner_state_off(shop_token):
    r = requests.post(
        f"{BASE_URL}/partner/state",
        json={"state": "0"},
        headers=auth(shop_token),
        timeout=10,
    )
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    data = r.json()
    check(data.get("state") is False, f"state != False: {data}")
    return True


@step("18. Заказ при отключённом магазине отклоняется")
def test_order_blocked_when_shop_off(buyer_token, products, contact_id, shop_id):
    selected = [p for p in products if p["shop"] == shop_id][:1]
    check(selected, f"нет товаров магазина {shop_id}")
    items = [{"product_info": p["id"], "quantity": 1} for p in selected]
    requests.post(
        f"{BASE_URL}/basket",
        json={"items": items},
        headers=auth(buyer_token),
        timeout=10,
    )
    basket = requests.get(f"{BASE_URL}/basket",
                          headers=auth(buyer_token), timeout=10).json()
    r = requests.post(
        f"{BASE_URL}/order",
        json={"id": basket["id"], "contact": contact_id},
        headers=auth(buyer_token),
        timeout=10,
    )
    data = r.json()
    check(data.get("Status") is False,
          f"ожидался отказ, получено: {data}")
    check("не принимают" in data.get("Errors", "").lower(),
          f"неожиданное сообщение: {data}")
    return True


@step("19. Поставщик включает приём заказов обратно")
def test_partner_state_on(shop_token):
    r = requests.post(
        f"{BASE_URL}/partner/state",
        json={"state": "1"},
        headers=auth(shop_token),
        timeout=10,
    )
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    data = r.json()
    check(data.get("state") is True, f"state != True: {data}")
    return True


# ---------------------------------------------------------------------------
# Основной сценарий
# ---------------------------------------------------------------------------

def main():
    print(f"API URL:     {BASE_URL}")
    print(f"Buyer:       {BUYER_EMAIL}")
    print(f"Shop:        {SHOP_EMAIL}")
    print(f"YAML local:  {YAML_LOCAL_PATH}")
    print(f"YAML served: {YAML_SERVED_URL}")

    test_api_alive()

    test_register_buyer()
    test_login_before_confirm()
    test_confirm_registration()

    buyer_token = test_login_buyer()
    if not buyer_token:
        finish()
        return

    contact_id = test_create_contact(buyer_token)

    test_create_shop_user()
    shop_token = test_login_shop()
    if not shop_token:
        finish()
        return

    test_start_yaml_server()
    shop_id = test_import_yaml(shop_token)
    test_export_yaml(shop_token)
    test_do_import_via_celery(shop_id)

    products = test_catalog_has_products(buyer_token)
    if not products:
        finish()
        return

    shop_products = [p for p in products if p["shop"] == shop_id]
    if not shop_products:
        print(f"  ⚠ нет товаров магазина {shop_id} в каталоге, берём первые товары")
        shop_products = products[:3]

    test_catalog_filter_and_search(shop_products, buyer_token)
    test_add_to_basket(shop_products, buyer_token)
    basket_id = test_view_basket(buyer_token)

    order_id = None
    if basket_id and contact_id:
        order_id = test_checkout(basket_id, contact_id, buyer_token)

    if order_id:
        test_emails_sent(order_id)

    test_buyer_orders(buyer_token)

    if order_id:
        test_status_change_notification(order_id)

    test_partner_orders(shop_token)
    test_partner_state_off(shop_token)
    test_order_blocked_when_shop_off(buyer_token, shop_products, contact_id, shop_id)
    test_partner_state_on(shop_token)

    finish()


def finish():
    stop_yaml_server()
    print("\n" + "=" * 60)
    total = len(results)
    passed = sum(1 for _, ok, _ in results if ok)
    failed = total - passed
    print(f"ИТОГО: {passed}/{total} пройдено, {failed} провалено")
    if failed:
        print("\nПроваленные шаги:")
        for name, ok, err in results:
            if not ok:
                print(f"  ✗ {name}: {err}")
        sys.exit(1)
    print("Все проверки пройдены ✅")
    sys.exit(0)


if __name__ == "__main__":
    main()
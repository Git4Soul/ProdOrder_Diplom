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
"""

import os
import sys
import time
import random
import string
import subprocess
import requests


BASE_URL = "http://localhost:8000/api"
YAML_LOCAL_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "shop1.yaml")
YAML_CONTAINER_PATH = "/tmp/shop1.yaml"
YAML_SERVED_URL = "http://127.0.0.1:8765/shop1.yaml"   # адрес внутри контейнера web

# Уникальный суффикс, чтобы повторные запуски не конфликтовали по email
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


# ---------------------------------------------------------------------------
# Управление HTTP-сервером внутри контейнера web
# ---------------------------------------------------------------------------

def start_yaml_server():
    """Копирует shop1.yaml в контейнер и поднимает внутри web HTTP-сервер на 8765."""
    global _http_server_proc

    if not os.path.isfile(YAML_LOCAL_PATH):
        raise FileNotFoundError(
            f"Не найден файл {YAML_LOCAL_PATH}. Положите shop1.yaml в корень проекта."
        )

    # 1. Копируем файл в контейнер
    cp = subprocess.run(
        ["docker-compose", "cp", YAML_LOCAL_PATH, f"web:{YAML_CONTAINER_PATH}"],
        capture_output=True, text=True, timeout=30,
    )
    if cp.returncode != 0:
        raise RuntimeError(f"docker-compose cp не удался: {cp.stderr.strip()}")

    # 2. Запускаем python -m http.server в фоне внутри контейнера web
    #    Слушает 0.0.0.0:8765, отдаёт файлы из /tmp
    _http_server_proc = subprocess.Popen(
        [
            "docker-compose", "exec", "-T", "web",
            "sh", "-c",
            "cd /tmp && exec python -m http.server 8765 --bind 0.0.0.0",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    # 3. Ждём, пока сервер начнёт отвечать. Проверяем через curl изнутри контейнера,
    #    чтобы не зависеть от проброса портов наружу.
    deadline = time.time() + 10
    while time.time() < deadline:
        probe = subprocess.run(
            [
                "docker-compose", "exec", "-T", "web",
                "python", "-c",
                "import urllib.request;"
                f"urllib.request.urlopen('{YAML_SERVED_URL}', timeout=1).read()",
            ],
            capture_output=True, text=True, timeout=10,
        )
        if probe.returncode == 0:
            return
        time.sleep(0.3)

    raise RuntimeError("HTTP-сервер внутри контейнера не поднялся за 10 секунд")


def stop_yaml_server():
    """Останавливает фоновый HTTP-сервер."""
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


@step("2. Регистрация покупателя")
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
    return data["user_id"]


@step("3. Логин покупателя")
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
        capture_output=True, text=True, timeout=60,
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
    return True


@step("9. Каталог содержит товары")
def test_catalog_has_products(buyer_token):
    r = requests.get(f"{BASE_URL}/products", headers=auth(buyer_token), timeout=10)
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    items = r.json()
    check(isinstance(items, list) and len(items) > 0,
          f"каталог пуст: {items}")
    return items


@step("10. Фильтрация каталога по магазину")
def test_catalog_filter(products, buyer_token):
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


@step("14. Список заказов покупателя")
def test_buyer_orders(buyer_token):
    r = requests.get(f"{BASE_URL}/order", headers=auth(buyer_token), timeout=10)
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    orders = r.json()
    check(len(orders) > 0, "у покупателя нет заказов")
    check(all(o["state"] != "basket" for o in orders),
          "корзина попала в список заказов")
    return orders


@step("15. Поставщик видит свои заказы")
def test_partner_orders(shop_token):
    r = requests.get(f"{BASE_URL}/partner/orders", headers=auth(shop_token), timeout=10)
    check(r.status_code == 200, f"HTTP {r.status_code}: {r.text}")
    orders = r.json()
    check(len(orders) > 0, "поставщик не видит ни одного заказа")
    return orders


@step("16. Поставщик отключает приём заказов")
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


@step("17. Заказ при отключённом магазине отклоняется")
def test_order_blocked_when_shop_off(buyer_token, products, contact_id):
    selected = products[:1]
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


@step("18. Поставщик включает приём заказов обратно")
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
    test_import_yaml(shop_token)

    products = test_catalog_has_products(buyer_token)
    if not products:
        finish()
        return

    test_catalog_filter(products, buyer_token)
    test_add_to_basket(products, buyer_token)
    basket_id = test_view_basket(buyer_token)

    if basket_id and contact_id:
        test_checkout(basket_id, contact_id, buyer_token)

    test_buyer_orders(buyer_token)
    test_partner_orders(shop_token)
    test_partner_state_off(shop_token)
    test_order_blocked_when_shop_off(buyer_token, products, contact_id)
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
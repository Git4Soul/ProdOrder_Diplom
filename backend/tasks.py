from celery import shared_task
from backend.services import import_shop_yaml

from backend.emails import (
    send_registration_confirmation as _send_registration_confirmation,
    send_order_to_admin as _send_order_to_admin,
    send_order_confirmation_to_client as _send_order_confirmation_to_client,
    send_order_status_notification as _send_order_status_notification,
)


@shared_task
def send_registration_confirmation_task(user_id: int):
    from backend.models import User
    user = User.objects.filter(id=user_id).first()
    if user:
        _send_registration_confirmation(user)


@shared_task
def send_order_to_admin_task(order_id: int):
    from backend.models import Order
    order = Order.objects.filter(id=order_id).first()
    if order:
        _send_order_to_admin(order)


@shared_task
def send_order_confirmation_to_client_task(order_id: int):
    from backend.models import Order
    order = Order.objects.filter(id=order_id).first()
    if order:
        _send_order_confirmation_to_client(order)


@shared_task
def send_order_status_notification_task(order_id: int):
    from backend.models import Order
    order = Order.objects.filter(id=order_id).first()
    if order:
        _send_order_status_notification(order)


@shared_task
def do_import(shop_id: int, url: str):
    import_shop_yaml(shop_id, url)
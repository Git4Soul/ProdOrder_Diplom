from django.core.mail import send_mail
from django.conf import settings
from django.utils.http import urlsafe_base64_encode
from django.utils.encoding import force_bytes
from backend.tokens import account_activation_token

from backend.models import Order

def send_registration_confirmation(user):
    """Отправляет письмо с токеном подтверждения регистрации."""
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = account_activation_token.make_token(user)

    # Ссылка ведёт на API-эндпоинт подтверждения
    confirm_url = (
        f"http://localhost:8000/api/user/register/confirm"
        f"?uid={uid}&token={token}"
    )

    subject = "Подтверждение регистрации в ProdOrder"
    message = (
        f"Здравствуйте, {user.first_name or user.email}!\n\n"
        f"Для завершения регистрации перейдите по ссылке:\n"
        f"{confirm_url}\n\n"
        f"Если вы не регистрировались — просто игнорируйте это письмо."
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )


def _format_order_items(order: Order) -> str:
    """Форматирует позиции заказа в текстовый список."""
    lines = []
    items = (
        order.ordered_items
        .select_related('product_info__product', 'product_info__shop')
        .all()
    )
    for item in items:
        pi = item.product_info
        lines.append(
            f"  - {pi.product.name} (модель: {pi.model or '—'}), "
            f"магазин: {pi.shop.name}, "
            f"цена: {pi.price} руб., "
            f"количество: {item.quantity} шт."
        )
    return "\n".join(lines) if lines else "  (позиций нет)"


def send_order_to_admin(order: Order) -> None:
    """Отправляет накладную администратору для исполнения заказа."""
    contact = order.contact
    if contact:
        address = f"{contact.city}, {contact.street}"
        if contact.house:
            address += f", д. {contact.house}"
        if contact.structure:
            address += f", к. {contact.structure}"
        if contact.building:
            address += f", стр. {contact.building}"
        if contact.apartment:
            address += f", кв. {contact.apartment}"
        phone = contact.phone
    else:
        address = "—"
        phone = "—"

    subject = f"Накладная по заказу #{order.id}"
    message = (
        f"Поступил новый заказ #{order.id}.\n\n"
        f"Покупатель: {order.user.email}\n"
        f"Телефон: {phone}\n"
        f"Адрес: {address}\n\n"
        f"Состав заказа:\n{_format_order_items(order)}\n\n"
        f"Статус: {order.get_state_display()}\n"
        f"Дата: {order.dt.strftime('%Y-%m-%d %H:%M:%S')}"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[settings.ADMIN_ORDER_EMAIL],
        fail_silently=False,
    )


def send_order_confirmation_to_client(order: Order) -> None:
    """Отправляет клиенту подтверждение приёма заказа."""
    subject = f"Ваш заказ #{order.id} принят"
    message = (
        f"Здравствуйте, {order.user.first_name or order.user.email}!\n\n"
        f"Ваш заказ #{order.id} успешно принят в обработку.\n\n"
        f"Состав заказа:\n{_format_order_items(order)}\n\n"
        f"Статус: {order.get_state_display()}\n"
        f"Дата оформления: {order.dt.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        f"Спасибо за заказ!"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[order.user.email],
        fail_silently=False,
    )


def send_order_status_notification(order: Order) -> None:
    """Уведомляет клиента о смене статуса заказа."""
    subject = f"Статус заказа #{order.id} изменён: {order.get_state_display()}"
    message = (
        f"Здравствуйте, {order.user.first_name or order.user.email}!\n\n"
        f"Статус вашего заказа #{order.id} изменён на: {order.get_state_display()}.\n\n"
        f"Состав заказа:\n{_format_order_items(order)}\n\n"
        f"Дата: {order.dt.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        f"Спасибо за заказ!"
    )
    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[order.user.email],
        fail_silently=False,
    )
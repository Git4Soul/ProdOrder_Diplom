from django.contrib import admin, messages

from backend.tasks import send_order_status_notification_task, do_import
from backend.models import (
    User, Shop, Category, Product, ProductInfo, Parameter,
    ProductParameter, Contact, Order, OrderItem
)


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ('email', 'first_name', 'last_name', 'type', 'is_active', 'is_staff')
    list_filter = ('type', 'is_active', 'is_staff')
    search_fields = ('email', 'first_name', 'last_name')
    ordering = ('email',)


@admin.register(Shop)
class ShopAdmin(admin.ModelAdmin):
    list_display = ('name', 'user', 'state', 'url')
    list_filter = ('state',)
    search_fields = ('name',)
    fields = ('name', 'user', 'state', 'url')
    actions = ['trigger_import']

    @admin.action(description='Запустить импорт прайса (Celery)')
    def trigger_import(self, request, queryset):
        for shop in queryset:
            if not shop.url:
                self.message_user(
                    request,
                    f"У магазина {shop.name} не указан URL",
                    level=messages.WARNING,
                )
                continue
            do_import.delay(shop.id, shop.url)
        self.message_user(
            request,
            "Задачи импорта поставлены в очередь",
            level=messages.SUCCESS,
        )


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('name',)
    search_fields = ('name',)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('name', 'category')
    list_filter = ('category',)
    search_fields = ('name',)


@admin.register(ProductInfo)
class ProductInfoAdmin(admin.ModelAdmin):
    list_display = ('product', 'shop', 'model', 'price', 'price_rrc', 'quantity')
    list_filter = ('shop',)
    search_fields = ('product__name', 'model')


@admin.register(Parameter)
class ParameterAdmin(admin.ModelAdmin):
    list_display = ('name',)
    search_fields = ('name',)


@admin.register(ProductParameter)
class ProductParameterAdmin(admin.ModelAdmin):
    list_display = ('product_info', 'parameter', 'value')
    list_filter = ('parameter',)


@admin.register(Contact)
class ContactAdmin(admin.ModelAdmin):
    list_display = ('user', 'city', 'street', 'phone')


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = ('product_info', 'quantity')


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'dt', 'state', 'contact', 'total_display')
    list_filter = ('state',)
    search_fields = ('user__email',)
    readonly_fields = ('dt',)
    inlines = [OrderItemInline]
    actions = [
        'mark_confirmed', 'mark_assembled', 'mark_sent',
        'mark_delivered', 'mark_canceled',
    ]

    def total_display(self, obj):
        total = sum(
            item.product_info.price * item.quantity
            for item in obj.ordered_items.all()
        )
        return f"{total} руб."
    total_display.short_description = 'Сумма'

    def _change_state(self, request, queryset, new_state):
        updated = 0
        notified = 0
        for order in queryset:
            if order.state == new_state:
                continue
            order.state = new_state
            order.save(update_fields=['state'])
            updated += 1
            try:
                send_order_status_notification_task.delay(order.id)
                notified += 1
            except Exception as e:
                self.message_user(
                    request,
                    f"Заказ #{order.id}: ошибка отправки письма: {e}",
                    level=messages.WARNING,
                )
        self.message_user(
            request,
            f"Обновлено заказов: {updated}, писем отправлено: {notified}",
            level=messages.SUCCESS,
        )

    @admin.action(description='Подтвердить заказ (confirmed)')
    def mark_confirmed(self, request, queryset):
        self._change_state(request, queryset, 'confirmed')

    @admin.action(description='Собрать заказ (assembled)')
    def mark_assembled(self, request, queryset):
        self._change_state(request, queryset, 'assembled')

    @admin.action(description='Отправить заказ (sent)')
    def mark_sent(self, request, queryset):
        self._change_state(request, queryset, 'sent')

    @admin.action(description='Доставить заказ (delivered)')
    def mark_delivered(self, request, queryset):
        self._change_state(request, queryset, 'delivered')

    @admin.action(description='Отменить заказ (canceled)')
    def mark_canceled(self, request, queryset):
        self._change_state(request, queryset, 'canceled')


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = ('order', 'product_info', 'quantity')
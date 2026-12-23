from requests import get
from yaml import load as load_yaml, Loader

from backend.models import (
    Shop, Category, Product, ProductInfo, Parameter, ProductParameter
)


def import_shop_yaml(shop_id: int, url: str) -> dict:
    """
    Импортирует прайс YAML по URL для магазина shop_id.
    Возвращает словарь с результатом: {'Status': True} или {'Status': False, 'Errors': ...}.
    """
    try:
        stream = get(url).content
        data = load_yaml(stream, Loader=Loader)
    except Exception as e:
        return {'Status': False, 'Errors': f'Ошибка загрузки YAML: {e}'}

    shop = Shop.objects.filter(id=shop_id).first()
    if not shop:
        return {'Status': False, 'Errors': f'Магазин {shop_id} не найден'}

    # Обновляем имя и URL магазина
    shop.name = data.get('shop', shop.name)
    if url:
        shop.url = url
    shop.save(update_fields=['name', 'url'])

    for category in data.get('categories', []):
        category_object, _ = Category.objects.get_or_create(
            id=category['id'], defaults={'name': category['name']}
        )
        category_object.shops.add(shop.id)

    # Полное обновление прайса магазина
    ProductInfo.objects.filter(shop_id=shop.id).delete()

    for item in data.get('goods', []):
        product, created = Product.objects.get_or_create(
            name=item['name'],
            category_id=item['category'],
            defaults={'description': item.get('description', '')},
        )
        if not created and item.get('description') and not product.description:
            product.description = item['description']
            product.save(update_fields=['description'])

        product_info = ProductInfo.objects.create(
            product_id=product.id,
            external_id=item['id'],
            model=item['model'],
            price=item['price'],
            price_rrc=item['price_rrc'],
            quantity=item['quantity'],
            shop_id=shop.id,
        )
        for name, value in item.get('parameters', {}).items():
            parameter_object, _ = Parameter.objects.get_or_create(name=name)
            ProductParameter.objects.create(
                product_info_id=product_info.id,
                parameter_id=parameter_object.id,
                value=value,
            )

    return {'Status': True}
import ujson as json
from requests import get
import yaml
from yaml import load as load_yaml, Loader
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import IntegrityError
from django.db.models import Q
from django.http import JsonResponse, HttpResponse
from django.contrib.auth import authenticate
from rest_framework.authtoken.models import Token
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny
from django.utils.http import urlsafe_base64_decode
from django.utils.encoding import force_str
from backend.tokens import account_activation_token

from backend.emails import (
    send_order_to_admin,
    send_order_confirmation_to_client,
    send_registration_confirmation
)

from backend.models import (
    User, Shop, Category, Product, ProductInfo, Parameter,
    ProductParameter, Contact, Order, OrderItem
)
from backend.serializers import (
    ContactSerializer, UserSerializer, CategorySerializer,
    ProductInfoSerializer, OrderSerializer
)


class RegisterAccount(APIView):
    """Регистрация покупателя."""
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        required = {'first_name', 'last_name', 'email', 'password'}
        if not required.issubset(request.data):
            return JsonResponse({'Status': False, 'Errors': 'Не указаны все необходимые аргументы'})

        try:
            user = User.objects.create_user(
                first_name=request.data['first_name'],
                last_name=request.data['last_name'],
                email=request.data['email'],
                password=request.data['password'],
                company=request.data.get('company', ''),
                position=request.data.get('position', ''),
                type='buyer',
                is_active=False,          # аккаунт неактивен до подтверждения
            )
        except IntegrityError:
            return JsonResponse({'Status': False, 'Errors': 'Пользователь с таким email уже существует'})

        # Отправка письма с подтверждением
        try:
            send_registration_confirmation(user)
        except Exception as e:
            print(f"[emails] Не удалось отправить письмо регистрации: {e}")

        return JsonResponse({
            'Status': True,
            'user_id': user.id,
            'message': 'Письмо с подтверждением отправлено на email',
        })


class ConfirmAccount(APIView):
    """Подтверждение регистрации по токену из письма (GET и POST)."""
    permission_classes = [AllowAny]

    def get(self, request, *args, **kwargs):
        uid = request.query_params.get('uid')
        token = request.query_params.get('token')
        return self._confirm(uid, token)

    def post(self, request, *args, **kwargs):
        uid = request.data.get('uid')
        token = request.data.get('token')
        return self._confirm(uid, token)

    def _confirm(self, uid, token):
        if not uid or not token:
            return JsonResponse(
                {'Status': False, 'Errors': 'Не указаны uid или token'},
                status=400,
            )

        try:
            user_id = force_str(urlsafe_base64_decode(uid))
            user = User.objects.get(pk=user_id)
        except (TypeError, ValueError, OverflowError, User.DoesNotExist):
            return JsonResponse(
                {'Status': False, 'Errors': 'Неверная ссылка подтверждения'},
                status=400,
            )

        if user.is_active:
            return JsonResponse(
                {'Status': False, 'Errors': 'Аккаунт уже активирован'},
                status=400,
            )

        if not account_activation_token.check_token(user, token):
            return JsonResponse(
                {'Status': False, 'Errors': 'Токен недействителен или истёк'},
                status=400,
            )

        user.is_active = True
        user.save(update_fields=['is_active'])

        return JsonResponse({'Status': True, 'message': 'Аккаунт активирован'})


class LoginAccount(APIView):
    """Авторизация по email и паролю, возвращает токен."""
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        if {'email', 'password'}.issubset(request.data):
            user = authenticate(request, username=request.data['email'], password=request.data['password'])
            if user is None:
                return JsonResponse({'Status': False, 'Errors': 'Не удалось авторизоваться'}, status=403)
            if not user.is_active:
                return JsonResponse(
                    {'Status': False, 'Errors': 'Аккаунт не подтверждён. Проверьте email.'},
                    status=403,
                )
            token, _ = Token.objects.get_or_create(user=user)
            return JsonResponse({'Status': True, 'token': token.key})
        return JsonResponse({'Status': False, 'Errors': 'Не указаны все необходимые аргументы'}, status=400)


class AccountDetails(APIView):
    """Просмотр и редактирование профиля."""

    def get(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        serializer = UserSerializer(request.user)
        return Response(serializer.data)

    def post(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        editable = {'first_name', 'last_name', 'company', 'position', 'password'}
        for field in editable:
            if field in request.data:
                if field == 'password':
                    request.user.set_password(request.data['password'])
                else:
                    setattr(request.user, field, request.data[field])
        request.user.save()
        return JsonResponse({'Status': True})


class ContactView(APIView):
    """Управление контактными данными покупателя."""

    def get(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        contacts = Contact.objects.filter(user_id=request.user.id)
        return Response(ContactSerializer(contacts, many=True).data)

    def post(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        required = {'city', 'street', 'phone'}
        if not required.issubset(request.data):
            return JsonResponse({'Status': False, 'Errors': 'Не указаны все необходимые аргументы'})
        serializer = ContactSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save(user=request.user)
            return JsonResponse({'Status': True, 'id': serializer.instance.id})
        return JsonResponse({'Status': False, 'Errors': serializer.errors})

    def put(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        contact_id = request.data.get('id')
        if not contact_id:
            return JsonResponse({'Status': False, 'Errors': 'Не указан id контакта'})
        contact = Contact.objects.filter(id=contact_id, user_id=request.user.id).first()
        if not contact:
            return JsonResponse({'Status': False, 'Errors': 'Контакт не найден'}, status=404)
        for field in ('city', 'street', 'house', 'structure', 'building', 'apartment', 'phone'):
            if field in request.data:
                setattr(contact, field, request.data[field])
        contact.save()
        return JsonResponse({'Status': True})

    def delete(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        contact_id = request.data.get('id')
        if not contact_id:
            return JsonResponse({'Status': False, 'Errors': 'Не указан id контакта'})
        deleted, _ = Contact.objects.filter(id=contact_id, user_id=request.user.id).delete()
        return JsonResponse({'Status': bool(deleted)})


class CategoryView(APIView):
    """Список категорий."""

    def get(self, request, *args, **kwargs):
        categories = Category.objects.all()
        return Response(CategorySerializer(categories, many=True).data)


class ShopView(APIView):
    """Список магазинов."""

    def get(self, request, *args, **kwargs):
        shops = Shop.objects.filter(state=True).values('id', 'name')
        return JsonResponse({'shops': list(shops)})


class ProductInfoView(APIView):
    """Каталог товаров с фильтрацией по магазину, категории и поиском."""

    def get(self, request, *args, **kwargs):
        query = Q(shop__state=True)
        shop_id = request.query_params.get('shop_id')
        category_id = request.query_params.get('category_id')
        search = request.query_params.get('search')

        if shop_id:
            query &= Q(shop_id=shop_id)
        if category_id:
            query &= Q(product__category_id=category_id)
        if search:
            query &= Q(product__name__icontains=search)

        queryset = (
            ProductInfo.objects
            .filter(query)
            .select_related('shop', 'product__category')
            .prefetch_related('product_parameters__parameter')
            .distinct()
        )
        return Response(ProductInfoSerializer(queryset, many=True).data)


class BasketView(APIView):
    """Управление корзиной текущего пользователя."""

    def _get_basket(self, user):
        basket, _ = Order.objects.get_or_create(user=user, state='basket')
        return basket

    def get(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        basket = self._get_basket(request.user)
        basket = (
            Order.objects
            .filter(id=basket.id)
            .select_related('contact')
            .prefetch_related(
                'ordered_items__product_info__shop',
                'ordered_items__product_info__product__category',
                'ordered_items__product_info__product_parameters__parameter',
            )
            .first()
        )
        return Response(OrderSerializer(basket).data)

    def post(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        items = request.data.get('items')
        if not items:
            return JsonResponse({'Status': False, 'Errors': 'Не указаны все необходимые аргументы'})
        try:
            items = json.loads(items) if isinstance(items, str) else items
        except ValueError:
            return JsonResponse({'Status': False, 'Errors': 'Некорректный формат items'})

        basket = self._get_basket(request.user)
        created = 0
        for item in items:
            product_info_id = item.get('product_info')
            quantity = item.get('quantity')
            if not product_info_id or not quantity:
                continue
            try:
                obj, was_created = OrderItem.objects.update_or_create(
                    order=basket,
                    product_info_id=product_info_id,
                    defaults={'quantity': quantity},
                )
                created += 1
            except Exception:
                continue
        return JsonResponse({'Status': True, 'processed': created})

    def put(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        items = request.data.get('items')
        if not items:
            return JsonResponse({'Status': False, 'Errors': 'Не указаны все необходимые аргументы'})
        try:
            items = json.loads(items) if isinstance(items, str) else items
        except ValueError:
            return JsonResponse({'Status': False, 'Errors': 'Некорректный формат items'})

        basket = self._get_basket(request.user)
        updated = 0
        for item in items:
            item_id = item.get('id')
            quantity = item.get('quantity')
            if not item_id or quantity is None:
                continue
            updated += OrderItem.objects.filter(id=item_id, order=basket).update(quantity=quantity)
        return JsonResponse({'Status': True, 'updated': updated})

    def delete(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        items = request.data.get('items')
        if not items:
            return JsonResponse({'Status': False, 'Errors': 'Не указаны все необходимые аргументы'})
        try:
            items = json.loads(items) if isinstance(items, str) else items
        except ValueError:
            return JsonResponse({'Status': False, 'Errors': 'Некорректный формат items'})

        basket = self._get_basket(request.user)
        ids = [i.get('id') for i in items if i.get('id')]
        deleted, _ = OrderItem.objects.filter(order=basket, id__in=ids).delete()
        return JsonResponse({'Status': True, 'deleted': deleted})


class OrderView(APIView):
    """Просмотр и оформление заказов покупателя."""

    def get(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        orders = (
            Order.objects
            .filter(user_id=request.user.id)
            .exclude(state='basket')
            .select_related('contact')
            .prefetch_related(
                'ordered_items__product_info__shop',
                'ordered_items__product_info__product__category',
                'ordered_items__product_info__product_parameters__parameter',
            )
            .order_by('-dt')
        )
        return Response(OrderSerializer(orders, many=True).data)

    def post(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        required = {'id', 'contact'}
        if not required.issubset(request.data):
            return JsonResponse({'Status': False, 'Errors': 'Не указаны все необходимые аргументы'})

        try:
            basket = Order.objects.get(id=request.data['id'], user_id=request.user.id, state='basket')
        except Order.DoesNotExist:
            return JsonResponse({'Status': False, 'Errors': 'Корзина не найдена'}, status=404)

        contact = Contact.objects.filter(id=request.data['contact'], user_id=request.user.id).first()
        if not contact:
            return JsonResponse({'Status': False, 'Errors': 'Контакт не найден'}, status=404)

        if not basket.ordered_items.exists():
            return JsonResponse({'Status': False, 'Errors': 'Корзина пуста'})

        inactive_shops = (
            Shop.objects
            .filter(productinfo__orderitem__order=basket, state=False)
            .distinct()
            .values_list('name', flat=True)
        )
        if inactive_shops:
            return JsonResponse({
                'Status': False,
                'Errors': f"Магазины не принимают заказы: {', '.join(inactive_shops)}"
            })

        basket.state = 'new'
        basket.contact = contact
        basket.save()

        try:
            send_order_to_admin(basket)
            send_order_confirmation_to_client(basket)
        except Exception as e:
            print(f"[emails] Не удалось отправить письма по заказу #{basket.id}: {e}")

        return JsonResponse({'Status': True, 'order_id': basket.id})


class PartnerState(APIView):
    """Поставщик: получить/изменить статус приёма заказов."""

    def get(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        if request.user.type != 'shop':
            return JsonResponse({'Status': False, 'Error': 'Только для магазинов'}, status=403)
        shop = Shop.objects.filter(user_id=request.user.id).first()
        if not shop:
            return JsonResponse({'Status': False, 'Error': 'Магазин не найден'}, status=404)
        return JsonResponse({'state': shop.state})

    def post(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        if request.user.type != 'shop':
            return JsonResponse({'Status': False, 'Error': 'Только для магазинов'}, status=403)
        state = request.data.get('state')
        if state is None:
            return JsonResponse({'Status': False, 'Errors': 'Не указан параметр state'})
        shop = Shop.objects.filter(user_id=request.user.id).first()
        if not shop:
            return JsonResponse({'Status': False, 'Error': 'Магазин не найден'}, status=404)
        shop.state = bool(int(state)) if isinstance(state, str) else bool(state)
        shop.save()
        return JsonResponse({'Status': True, 'state': shop.state})


class PartnerUpdate(APIView):
    """Поставщик: импорт прайса из YAML по URL."""

    def post(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        if request.user.type != 'shop':
            return JsonResponse({'Status': False, 'Error': 'Только для магазинов'}, status=403)

        url = request.data.get('url')
        if not url:
            return JsonResponse({'Status': False, 'Errors': 'Не указаны все необходимые аргументы'})

        validate_url = URLValidator()
        try:
            validate_url(url)
        except ValidationError:
            return JsonResponse({'Status': False, 'Errors': 'Некорректный URL'})

        try:
            stream = get(url).content
            data = load_yaml(stream, Loader=Loader)
        except Exception as e:
            return JsonResponse({'Status': False, 'Errors': f'Ошибка загрузки YAML: {e}'})

        shop, _ = Shop.objects.get_or_create(name=data['shop'], user_id=request.user.id)

        for category in data.get('categories', []):
            category_object, _ = Category.objects.get_or_create(id=category['id'], defaults={'name': category['name']})
            category_object.shops.add(shop.id)

        # Полное обновление прайса магазина
        ProductInfo.objects.filter(shop_id=shop.id).delete()

        for item in data.get('goods', []):
            product, created = Product.objects.get_or_create(
                name=item['name'],
                category_id=item['category'],
                defaults={'description': item.get('description', '')},
            )
            # Если товар уже был, но описание пустое, а в YAML оно есть — обновим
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

        return JsonResponse({'Status': True})


class PartnerExport(APIView):
    """Поставщик: экспорт своего прайса в YAML."""

    def get(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        if request.user.type != 'shop':
            return JsonResponse({'Status': False, 'Error': 'Только для магазинов'}, status=403)

        shop = Shop.objects.filter(user_id=request.user.id).first()
        if not shop:
            return JsonResponse({'Status': False, 'Error': 'Магазин не найден'}, status=404)

        # Собираем товары магазина
        product_infos = (
            ProductInfo.objects
            .filter(shop_id=shop.id)
            .select_related('product__category')
            .prefetch_related('product_parameters__parameter')
        )

        # Формируем структуру, совместимую с shop1.yaml
        goods = []
        for pi in product_infos:
            parameters = {
                pp.parameter.name: pp.value
                for pp in pi.product_parameters.all()
            }
            goods.append({
                'id': pi.external_id,
                'category': pi.product.category_id,
                'model': pi.model,
                'name': pi.product.name,
                'price': pi.price,
                'price_rrc': pi.price_rrc,
                'quantity': pi.quantity,
                'parameters': parameters,
            })

        # Категории, к которым относятся товары магазина
        category_ids = {pi.product.category_id for pi in product_infos}
        categories = [
            {'id': c.id, 'name': c.name}
            for c in Category.objects.filter(id__in=category_ids)
        ]

        data = {
            'shop': shop.name,
            'categories': categories,
            'goods': goods,
        }

        yaml_text = yaml.dump(data, allow_unicode=True, sort_keys=False)

        response = HttpResponse(yaml_text, content_type='application/yaml')
        response['Content-Disposition'] = f'attachment; filename="shop_{shop.id}_export.yaml"'
        return response

class PartnerOrders(APIView):
    """Поставщик: список заказов с товарами из его прайса."""

    def get(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'Status': False, 'Error': 'Log in required'}, status=403)
        if request.user.type != 'shop':
            return JsonResponse({'Status': False, 'Error': 'Только для магазинов'}, status=403)

        orders = (
            Order.objects
            .filter(ordered_items__product_info__shop__user_id=request.user.id)
            .exclude(state='basket')
            .select_related('contact')
            .prefetch_related(
                'ordered_items__product_info__shop',
                'ordered_items__product_info__product__category',
                'ordered_items__product_info__product_parameters__parameter',
            )
            .distinct()
            .order_by('-dt')
        )
        return Response(OrderSerializer(orders, many=True).data)
from decimal import Decimal, ROUND_CEILING
from datetime import timedelta
from uuid import uuid4

from django.contrib import messages
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from mn2_user_auth.models import UserProfile
from mn2_user_auth.services import InsufficientBalance, adjust_internal_balance
from mn2_rpc.client import RPCError
from mn2_rpc.models import MN2Payment

from .forms import CheckoutForm
from .models import Order, OrderItem, Product, ProductCategory, UserProduct
from .payments import ShopPaymentError, create_order_payment, payment_qr_data_url, verify_order_payment

_CART_KEY = "mn2_shop_cart"
_CHECKOUT_KEY = "mn2_shop_checkout_key"
_MAX_CART_QUANTITY = 99


class ShopCheckoutError(ValueError):
    pass


def _session_cart(request):
    raw_cart = request.session.get(_CART_KEY, {})
    if not isinstance(raw_cart, dict):
        return {}
    cart = {}
    for slug, raw_quantity in raw_cart.items():
        try:
            quantity = int(raw_quantity)
        except (TypeError, ValueError):
            continue
        if 1 <= quantity <= _MAX_CART_QUANTITY:
            cart[str(slug)] = quantity
    return cart


def _cart_data(request):
    cart = _session_cart(request)
    products = {
        product.slug: product
        for product in Product.objects.filter(slug__in=cart, is_active=True).select_related("category")
    }
    items = []
    total = Decimal("0")
    can_checkout = bool(cart) and len(products) == len(cart)
    for slug, quantity in cart.items():
        product = products.get(slug)
        if product is None:
            continue
        line_total = None
        if product.price_points is None:
            can_checkout = False
        else:
            line_total = product.price_points * quantity
            total += line_total
        if product.product_type == Product.ProductType.PHYSICAL and product.stock_quantity is not None:
            if product.stock_quantity < quantity:
                can_checkout = False
        items.append({"product": product, "quantity": quantity, "line_total": line_total})
    return items, total if can_checkout else None, can_checkout


def catalog(request):
    category_slug = (request.GET.get("category") or "").strip()
    products = Product.objects.filter(is_active=True).select_related("category")
    if category_slug:
        products = products.filter(category__slug=category_slug)
    categories = ProductCategory.objects.filter(products__is_active=True).distinct()
    return render(
        request,
        "shop/catalog.html",
        {
            "products": products,
            "categories": categories,
            "selected_category": category_slug,
        },
    )


def product_detail(request, slug):
    product = get_object_or_404(Product.objects.select_related("category"), slug=slug, is_active=True)
    return render(request, "shop/product_detail.html", {"product": product})


def cart(request):
    items, total, can_checkout = _cart_data(request)
    return render(request, "shop/cart.html", {"items": items, "total": total, "can_checkout": can_checkout})


@require_POST
def cart_add(request, slug):
    product = get_object_or_404(Product, slug=slug, is_active=True)
    try:
        quantity = int(request.POST.get("quantity", "1"))
    except (TypeError, ValueError):
        quantity = 0
    if not 1 <= quantity <= _MAX_CART_QUANTITY:
        messages.error(request, "Choose a quantity between 1 and 99.")
        return redirect("shop:product_detail", slug=product.slug)

    updated = _session_cart(request)
    updated[product.slug] = min(_MAX_CART_QUANTITY, updated.get(product.slug, 0) + quantity)
    request.session[_CART_KEY] = updated
    messages.success(request, "Added to your cart.")
    return redirect("shop:cart")


@require_POST
def cart_remove(request, slug):
    updated = _session_cart(request)
    updated.pop(slug, None)
    request.session[_CART_KEY] = updated
    return redirect("shop:cart")


def _checkout_lines(cart, *, lock=False):
    if not cart:
        raise ShopCheckoutError("Your cart is empty.")
    query = Product.objects.filter(slug__in=cart, is_active=True)
    if lock:
        query = query.select_for_update()
    products = {product.slug: product for product in query}
    if len(products) != len(cart):
        raise ShopCheckoutError("A cart item is no longer available.")
    lines = []
    total = Decimal("0")
    for slug, quantity in cart.items():
        product = products[slug]
        if product.price_points is None:
            raise ShopCheckoutError(f"{product.name} is not priced in internal points yet.")
        if product.product_type == Product.ProductType.PHYSICAL and product.stock_quantity is not None:
            if product.stock_quantity < quantity:
                raise ShopCheckoutError(f"Not enough stock for {product.name}.")
        line_total = product.price_points * quantity
        total += line_total
        lines.append((product, quantity, line_total))
    return lines, total


def _complete_checkout(user, checkout_key, shipping, cart, payment_method):
    with transaction.atomic():
        profile = UserProfile.objects.select_for_update().get(user=user)
        existing = Order.objects.filter(idempotency_key=checkout_key).first()
        if existing:
            if existing.user_id != user.pk:
                raise ShopCheckoutError("This checkout request cannot be reused.")
            return existing

        lines, total = _checkout_lines(cart, lock=True)
        onchain = payment_method == Order.PaymentMethod.MN2_ONCHAIN
        if onchain:
            points_per_mn2 = settings.POINTS_PER_MN2
            if not settings.MN2_PAYMENTS_ENABLED:
                raise ShopCheckoutError("On-chain payments are disabled.")
            if points_per_mn2 is None or points_per_mn2 <= 0 or total <= 0:
                raise ShopCheckoutError("On-chain payment pricing is not configured for this order.")
        is_physical = any(product.product_type == Product.ProductType.PHYSICAL for product, _, _ in lines)
        if is_physical and not all(
            shipping.get(field)
            for field in (
                "shipping_full_name",
                "shipping_address1",
                "shipping_city",
                "shipping_postal_code",
                "shipping_country_code",
            )
        ):
            raise ShopCheckoutError("Complete the shipping address for physical products.")

        order = Order.objects.create(
            user=user,
            idempotency_key=checkout_key,
            payment_method=payment_method,
            status=Order.Status.PENDING_PAYMENT if onchain else Order.Status.PAID,
            fulfillment_status=(
                Order.FulfillmentStatus.PENDING if is_physical or onchain else Order.FulfillmentStatus.FULFILLED
            ),
            total_points=total,
            **(shipping if is_physical else {}),
        )
        for product, quantity, _ in lines:
            OrderItem.objects.create(
                order=order,
                product=product,
                legacy_id_snapshot=product.legacy_id or "",
                name_snapshot=product.name,
                product_type_snapshot=product.product_type,
                quantity=quantity,
                unit_price_points=product.price_points,
            )
            if product.product_type == Product.ProductType.DIGITAL:
                if not onchain:
                    inventory, created = UserProduct.objects.get_or_create(
                        user=user,
                        product=product,
                        defaults={"quantity": quantity, "last_order": order},
                    )
                    if not created:
                        inventory.quantity += quantity
                        inventory.last_order = order
                        inventory.save(update_fields=("quantity", "last_order", "updated_at"))
            elif product.stock_quantity is not None:
                product.stock_quantity -= quantity
                product.save(update_fields=("stock_quantity", "updated_at"))

        if not onchain and total > 0:
            adjust_internal_balance(
                profile_id=profile.pk,
                amount=-total,
                source="shop_checkout",
                reference=f"order:{checkout_key}",
            )
        if onchain:
            amount_due = (total / points_per_mn2).quantize(Decimal("0.00000001"), rounding=ROUND_CEILING)
            MN2Payment.objects.create(
                order=order,
                amount_due=amount_due,
                required_confirmations=settings.MN2_REQUIRED_CONFIRMATIONS,
                expires_at=timezone.now() + timedelta(minutes=settings.MN2_PAYMENT_EXPIRY_MINUTES),
            )
        return order


@login_required
@require_http_methods(["GET", "POST"])
def checkout(request):
    if request.method == "POST":
        retry_form = CheckoutForm(
            request.POST,
            requires_shipping=False,
            onchain_enabled=settings.MN2_PAYMENTS_ENABLED,
        )
        if retry_form.is_valid():
            existing = Order.objects.filter(idempotency_key=retry_form.cleaned_data["checkout_key"]).first()
            if existing:
                if existing.user_id != request.user.pk:
                    messages.error(request, "This checkout request cannot be reused.")
                    return redirect("shop:cart")
                request.session[_CART_KEY] = {}
                request.session.pop(_CHECKOUT_KEY, None)
                return redirect("shop:order_detail", order_id=existing.pk)

    items, total, can_checkout = _cart_data(request)
    if not items:
        messages.error(request, "Your cart is empty.")
        return redirect("shop:cart")
    if request.method == "POST" and not can_checkout:
        messages.error(request, "Every cart item must have a point price and available stock.")
        return redirect("shop:cart")

    requires_shipping = any(item["product"].product_type == Product.ProductType.PHYSICAL for item in items)
    if request.method == "GET":
        checkout_key = request.session.get(_CHECKOUT_KEY)
        if not checkout_key:
            checkout_key = str(uuid4())
            request.session[_CHECKOUT_KEY] = checkout_key
        form = CheckoutForm(
            initial={"checkout_key": checkout_key},
            requires_shipping=requires_shipping,
            onchain_enabled=settings.MN2_PAYMENTS_ENABLED,
        )
    else:
        form = CheckoutForm(
            request.POST,
            requires_shipping=requires_shipping,
            onchain_enabled=settings.MN2_PAYMENTS_ENABLED,
        )
        if form.is_valid():
            shipping = {
                key: form.cleaned_data[key]
                for key in (
                    "shipping_full_name",
                    "shipping_address1",
                    "shipping_address2",
                    "shipping_city",
                    "shipping_postal_code",
                    "shipping_country_code",
                )
            }
            try:
                order = _complete_checkout(
                    request.user,
                    form.cleaned_data["checkout_key"],
                    shipping,
                    _session_cart(request),
                    form.cleaned_data.get("payment_method") or Order.PaymentMethod.INTERNAL_POINTS,
                )
            except (ShopCheckoutError, InsufficientBalance, UserProfile.DoesNotExist) as exc:
                messages.error(request, str(exc))
            else:
                request.session[_CART_KEY] = {}
                request.session.pop(_CHECKOUT_KEY, None)
                if order.payment_method == Order.PaymentMethod.MN2_ONCHAIN:
                    try:
                        create_order_payment(order)
                    except RPCError:
                        messages.error(request, "The deposit address could not be created. The order was cancelled.")
                return redirect("shop:order_detail", order_id=order.pk)

    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    points_per_mn2 = settings.POINTS_PER_MN2
    onchain_estimate = None
    if (
        settings.MN2_PAYMENTS_ENABLED
        and points_per_mn2 is not None
        and points_per_mn2 > 0
        and total is not None
        and total > 0
    ):
        onchain_estimate = (total / points_per_mn2).quantize(
            Decimal("0.00000001"),
            rounding=ROUND_CEILING,
        )
    return render(
        request,
        "shop/checkout.html",
        {
            "items": items,
            "total": total,
            "can_checkout": can_checkout,
            "form": form,
            "requires_shipping": requires_shipping,
            "balance": profile.internal_balance,
            "onchain_enabled": settings.MN2_PAYMENTS_ENABLED,
            "onchain_estimate": onchain_estimate,
        },
    )


@login_required
def order_detail(request, order_id):
    order = get_object_or_404(
        Order.objects.prefetch_related("items__product"),
        pk=order_id,
        user=request.user,
    )
    payment = MN2Payment.objects.filter(order=order).first()
    if payment and payment.address:
        payment.qr_data_url = payment_qr_data_url(payment.address)
    return render(request, "shop/order_detail.html", {"order": order, "payment": payment})


@login_required
@require_POST
def verify_payment(request, order_id):
    order = get_object_or_404(Order, pk=order_id, user=request.user)
    try:
        payment = verify_order_payment(order=order)
    except RPCError:
        messages.error(request, "The MN2 daemon is unavailable; payment status was not changed.")
    except ShopPaymentError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Payment status: {payment.get_status_display()}.")
    return redirect("shop:order_detail", order_id=order.pk)

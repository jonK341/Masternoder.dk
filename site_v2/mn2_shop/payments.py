import base64
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from mn2_rpc.client import RPCError, new_deposit_address, received_by_address

from mn2_rpc.models import MN2Payment
from .models import Order, OrderItem, Product, UserProduct


class ShopPaymentError(ValueError):
    pass


def payment_qr_data_url(address):
    if not address:
        return None
    import qrcode
    from qrcode.image.svg import SvgPathImage

    qr = qrcode.QRCode(box_size=4, border=2)
    qr.add_data(address)
    qr.make(fit=True)
    image = qr.make_image(image_factory=SvgPathImage)
    encoded = base64.b64encode(image.to_string()).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


def create_order_payment(order):
    if not settings.MN2_PAYMENTS_ENABLED:
        raise ShopPaymentError("On-chain payments are disabled.")

    with transaction.atomic():
        payment = MN2Payment.objects.select_for_update().get(order=order)
        if payment.address or payment.status != MN2Payment.Status.ADDRESS_PENDING:
            return payment
        payment.status = MN2Payment.Status.ADDRESS_CREATING
        payment.save(update_fields=("status",))

    try:
        address = new_deposit_address(f"order-{order.pk}")
    except RPCError:
        _fail_payment_setup(order.pk)
        raise

    with transaction.atomic():
        payment = MN2Payment.objects.select_for_update().get(order=order)
        if payment.status == MN2Payment.Status.ADDRESS_CREATING:
            payment.address = address
            payment.status = MN2Payment.Status.AWAITING_PAYMENT
            payment.save(update_fields=("address", "status"))
        return payment


def _fail_payment_setup(order_id):
    with transaction.atomic():
        payment = MN2Payment.objects.select_for_update().get(order_id=order_id)
        payment.status = MN2Payment.Status.ERROR
        payment.last_error = "address_rpc_error"
        payment.last_checked_at = timezone.now()
        payment.save(update_fields=("status", "last_error", "last_checked_at"))
        order = Order.objects.select_for_update().get(pk=order_id)
        order.status = Order.Status.CANCELLED
        order.save(update_fields=("status",))
        _release_reserved_stock(order)


def _release_reserved_stock(order):
    for item in order.items.select_related("product").filter(
        product_type_snapshot=Product.ProductType.PHYSICAL
    ):
        product = item.product
        if product.stock_quantity is not None:
            product.stock_quantity += item.quantity
            product.save(update_fields=("stock_quantity", "updated_at"))


def _fulfill_paid_order(order):
    items = order.items.select_related("product")
    has_physical = False
    for item in items:
        if item.product_type_snapshot == Product.ProductType.PHYSICAL:
            has_physical = True
            continue
        entitlement, created = UserProduct.objects.get_or_create(
            user=order.user,
            product=item.product,
            defaults={"quantity": item.quantity, "last_order": order},
        )
        if not created:
            entitlement.quantity += item.quantity
            entitlement.last_order = order
            entitlement.save(update_fields=("quantity", "last_order", "updated_at"))
    order.fulfillment_status = (
        Order.FulfillmentStatus.PENDING if has_physical else Order.FulfillmentStatus.FULFILLED
    )
    order.save(update_fields=("fulfillment_status",))


def verify_order_payment(*, order):
    if not settings.MN2_PAYMENTS_ENABLED:
        raise ShopPaymentError("On-chain payments are disabled.")

    payment = MN2Payment.objects.get(order=order)
    if not payment.address:
        raise ShopPaymentError("A deposit address is not available for this order.")
    if payment.status in (MN2Payment.Status.ERROR, MN2Payment.Status.EXPIRED):
        raise ShopPaymentError("This payment is no longer active.")

    received = received_by_address(payment.address, 0)
    confirmed = received_by_address(payment.address, payment.required_confirmations)
    if confirmed > received:
        raise RPCError("MN2 RPC returned more confirmed funds than total received funds")
    now = timezone.now()

    with transaction.atomic():
        payment = MN2Payment.objects.select_for_update().get(pk=payment.pk)
        order = Order.objects.select_for_update().get(pk=order.pk)
        was_confirmed = payment.status in (MN2Payment.Status.CONFIRMED, MN2Payment.Status.REORGED)
        payment.received_amount = received
        payment.confirmed_amount = confirmed
        payment.last_checked_at = now

        if confirmed >= payment.amount_due:
            payment.status = MN2Payment.Status.CONFIRMED
            should_fulfill = order.status != Order.Status.PAID
            order.status = Order.Status.PAID
            order.save(update_fields=("status",))
            if should_fulfill:
                _fulfill_paid_order(order)
        elif was_confirmed:
            payment.status = MN2Payment.Status.REORGED
        elif now >= payment.expires_at:
            payment.status = MN2Payment.Status.EXPIRED
            if received > 0:
                payment.last_error = "partial_payment_expired"
            order.status = Order.Status.CANCELLED
            order.save(update_fields=("status",))
            _release_reserved_stock(order)
        elif received >= payment.amount_due:
            payment.status = MN2Payment.Status.CONFIRMING
        elif received > 0:
            payment.status = MN2Payment.Status.PARTIAL
        else:
            payment.status = MN2Payment.Status.AWAITING_PAYMENT
        payment.save(
            update_fields=(
                "received_amount",
                "confirmed_amount",
                "last_checked_at",
                "status",
                "last_error",
            )
        )
        return payment

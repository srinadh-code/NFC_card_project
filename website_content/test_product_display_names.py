from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.test import TestCase
from django.urls import reverse

from common.test_utils import make_user
from customer_management.customer_cart.models import Cart, CartItem
from orders.models import Order, OrderItem
from payments.models import CheckoutSession
from website_content.models import OrderCardProduct


class ProductDisplayNameMigrationTests(TestCase):
    def test_renames_products_and_saved_lines_without_changing_purchase_data(self):
        migration = import_module("website_content.migrations.0025_alter_ordercardproduct_card_type")
        user = make_user()
        cart = Cart.objects.create(customer=user)
        order = Order.objects.create(customer=user, amount="1498.00", payment_method="RAZORPAY")
        snapshots = []
        for slug, kind, old, new in (
            ("custom", "CUSTOM", "VR's Gateway Custom NFC Card", "NFC Digital Business Card"),
            ("google-review", "REVIEW", "Google Review Card", "NFC Google Review Card"),
        ):
            product = OrderCardProduct.objects.get(slug=slug, card_type=kind)
            OrderCardProduct.objects.filter(pk=product.pk).update(name=old)
            product.refresh_from_db()
            cart_item = CartItem.objects.create(cart=cart, product_id=product.product_id, card_type=kind,
                                               name=old, color_name="Black", price=product.price)
            order_item = OrderItem.objects.create(order=order, product_id=product.product_id, card_type=kind,
                                                 name=old, color="Black", qty=1, price=product.price)
            for obj in (product, cart_item, order_item):
                values = type(obj).objects.values().get(pk=obj.pk)
                snapshots.append((obj, {**values, "name": new}))

        other_item = OrderItem.objects.create(order=order, product_id="PRD-NEXORA-CUSTOM-OTHER", card_type="CUSTOM",
                                              name="Limited Edition", color="Black", qty=1, price="999.00")
        snapshots.append((other_item, OrderItem.objects.values().get(pk=other_item.pk)))
        lines = [
            {"product_id": "PRD-NEXORA-CUSTOM", "card_type": "CUSTOM", "name": "NFC Profile Card", "unit_price": "999.00", "qty": 1},
            {"product_id": "PRD-NEXORA-GOOGLE-REVIEW", "card_type": "REVIEW", "name": "Google Review Card", "unit_price": "499.00", "qty": 1},
        ]
        session = CheckoutSession.objects.create(customer=user, subtotal="1498.00", amount="1498.00", lines=lines)
        before = CheckoutSession.objects.values().get(pk=session.pk)
        product_count = OrderCardProduct.objects.count()

        migration.rename_products(apps, SimpleNamespace(connection=connection))

        self.assertEqual(OrderCardProduct.objects.count(), product_count)
        for obj, expected in snapshots:
            self.assertEqual(type(obj).objects.values().get(pk=obj.pk), expected)
        self.assertEqual(CheckoutSession.objects.values().get(pk=session.pk), {
            **before, "lines": [
                {**lines[0], "name": "NFC Digital Business Card"},
                {**lines[1], "name": "NFC Google Review Card"},
            ],
        })
        response = self.client.get(reverse("public-order-card-product", args=["google-review"]))
        self.assertEqual(response.json()["data"]["name"], "NFC Google Review Card")

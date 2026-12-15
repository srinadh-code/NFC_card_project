"""Explicit maintenance for abandoned sessions; gateway uncertainty is retained."""
from django.core.management.base import BaseCommand
from payments.models import CheckoutSession
from payments.reservations import expire_test_reservations, reservation_lifetime
from payments.services import cancel_checkout_session, CheckoutError
from django.utils import timezone
from datetime import timedelta


class Command(BaseCommand):
    help = "Expire abandoned test checkouts and reconcile old gateway checkouts without deleting history."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        expired = expire_test_reservations()
        pending, reconciled = 0, 0
        ids = list(CheckoutSession.objects.filter(
            provider=CheckoutSession.Provider.RAZORPAY, status=CheckoutSession.Status.CREATED,
            created_at__lte=timezone.now() - timedelta(seconds=reservation_lifetime()),
        ).values_list("public_id", flat=True)[:max(0, options["limit"])])
        for checkout_id in ids:
            try:
                result = cancel_checkout_session(checkout_id)
                if result["status"] == "PENDING":
                    pending += 1
                else:
                    reconciled += 1
            except CheckoutError:
                pending += 1
        self.stdout.write(f"Expired test checkouts: {expired}; reconciled gateway checkouts: {reconciled}; retained pending: {pending}")

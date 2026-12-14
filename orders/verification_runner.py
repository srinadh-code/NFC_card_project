"""Test runner allowing only the disposable loopback PostgreSQL server."""
import re
import socket
from unittest.mock import patch
from django.db.models.signals import post_save
from django.test.runner import DiscoverRunner


class OrderIDVerificationRunner(DiscoverRunner):
    def run_tests(self, *args, **kwargs):
        from orders.models import Order
        original_connect = socket.socket.connect
        original_dns = socket.getaddrinfo
        def connect(sock, address):
            if isinstance(address, tuple) and address[:2] == ('127.0.0.1', 55439):
                return original_connect(sock, address)
            raise AssertionError('External connections forbidden in isolated order tests')
        def dns(host, port, *a, **k):
            if host == '127.0.0.1' and str(port) == '55439':
                return original_dns(host, port, *a, **k)
            raise AssertionError('External DNS forbidden in isolated order tests')
        def verify(sender, instance, created, **kw):
            if created and not instance.order_number.startswith('NXTRK'):
                assert re.fullmatch(r'VRG-\d{4}-\d{6}', instance.order_number), instance.order_number
        post_save.connect(verify, sender=Order, weak=False)
        try:
            with patch('socket.socket.connect', connect), patch('socket.getaddrinfo', dns):
                return super().run_tests(*args, **kwargs)
        finally:
            post_save.disconnect(verify, sender=Order)

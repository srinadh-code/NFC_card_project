"""Disposable loopback PostgreSQL only. Never reads DATABASE_URL or .env."""
from .security_test_settings import *
DATABASES = {'default': {'ENGINE': 'django.db.backends.postgresql', 'NAME': 'postgres', 'USER': 'order_test', 'HOST': '127.0.0.1', 'PORT': '55439', 'TEST': {'NAME': 'test_sequential_orders'}}}
TEST_RUNNER = 'orders.verification_runner.OrderIDVerificationRunner'

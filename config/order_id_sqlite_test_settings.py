from .security_test_settings import *
import os
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:', 'OPTIONS': {'timeout': 20}, 'TEST': {'NAME': str(BASE_DIR.parent / '.tmp' / f'test-order-concurrency-{os.getpid()}.sqlite3')}}}
TEST_RUNNER = 'orders.verification_runner.OrderIDVerificationRunner'

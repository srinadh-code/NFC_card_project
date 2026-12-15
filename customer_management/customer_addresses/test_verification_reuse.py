from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
import time

from django.core.cache import cache
from django.test import SimpleTestCase

from . import pincode


class VerificationReuseTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.address = dict(city="Hyderabad", district="Hyderabad", state="Telangana",
                            pincode="500001", address_line1="12 Main Road", country="India")

    def tearDown(self):
        cache.clear()

    def test_success_reused_and_each_address_field_invalidates(self):
        with patch.object(pincode, "_verify_address", return_value=pincode.AddressVerification({})) as verify:
            pincode.verify_address(**self.address)
            pincode.verify_address(**self.address)
            self.assertEqual(verify.call_count, 1)
            pincode.verify_address(**{**self.address, "address_line1": " 12   MAIN ROAD "})
            self.assertEqual(verify.call_count, 1)
            for field in ("address_line1", "address_line2", "landmark", "locality", "city", "district", "state", "country", "pincode"):
                pincode.verify_address(**{**self.address, field: "changed"})
            self.assertEqual(verify.call_count, 10)
            with patch("time.time", return_value=time.time() + pincode.VERIFICATION_CACHE_SECONDS + 1):
                pincode.verify_address(**self.address)
            self.assertEqual(verify.call_count, 11)

    def test_invalid_and_network_failures_are_not_cached(self):
        with patch.object(pincode, "_verify_address", side_effect=[
            pincode.AddressVerification({"pincode": "Invalid"}),
            pincode.PincodeServiceUnavailable(), pincode.AddressVerification({}),
        ]) as verify:
            self.assertFalse(pincode.verify_address(**self.address).verified)
            with self.assertRaises(pincode.PincodeServiceUnavailable):
                pincode.verify_address(**self.address)
            self.assertTrue(pincode.verify_address(**self.address).verified)
            self.assertTrue(pincode.verify_address(**self.address).verified)
            self.assertEqual(verify.call_count, 3)

    def test_identical_concurrent_verification_runs_once(self):
        started, release = Event(), Event()
        def check(**kwargs):
            started.set()
            self.assertTrue(release.wait(5))
            return pincode.AddressVerification({})
        with patch.object(pincode, "_verify_address", side_effect=check) as verify, ThreadPoolExecutor(2) as pool:
            first = pool.submit(pincode.verify_address, **self.address)
            self.assertTrue(started.wait(5))
            second = pool.submit(pincode.verify_address, **self.address)
            release.set()
            self.assertTrue(first.result().verified)
            self.assertTrue(second.result().verified)
            self.assertEqual(verify.call_count, 1)

    def test_district_confirmation_cannot_bypass_stricter_validation(self):
        with patch.object(pincode, "_verify_address", return_value=pincode.AddressVerification({})) as verify:
            pincode.verify_address(**self.address, district_confirmed=True)
            pincode.verify_address(**self.address, district_confirmed=False)
            self.assertEqual(verify.call_count, 2)

    def test_save_verify_and_checkout_share_success(self):
        with patch.object(pincode, "_verify_address", return_value=pincode.AddressVerification({})) as verify:
            pincode.verify_address(**self.address, district_confirmed=False)  # Save
            pincode.verify_address(**self.address, district_confirmed=True)  # Status
            pincode.verify_address(**self.address, district_confirmed=True)  # Pay
            self.assertEqual(verify.call_count, 1)

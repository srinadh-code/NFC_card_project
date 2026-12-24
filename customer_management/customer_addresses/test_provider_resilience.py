from unittest.mock import Mock, patch

import requests
from django.test import SimpleTestCase, override_settings

from . import pincode


@override_settings(PINCODE_DIRECTORY_URL="")
class ProviderResilienceTests(SimpleTestCase):
    def response(self, data):
        return Mock(json=Mock(return_value=data))

    def test_timeout_retries_once(self):
        with patch.object(pincode.requests, "get", side_effect=[requests.Timeout(), self.response([{"Status": "Error", "PostOffice": None}])]) as get:
            self.assertEqual(pincode._fetch_from_india_post("506343"), [])
            self.assertEqual(get.call_count, 2)

    def test_exhausted_timeout_is_unavailable(self):
        with patch.object(pincode.requests, "get", side_effect=requests.Timeout()) as get:
            with self.assertRaises(pincode.PincodeServiceUnavailable):
                pincode._fetch_from_india_post("506343")
            self.assertEqual(get.call_count, 2)

    @override_settings(PINCODE_FALLBACK_API_URL="https://directory.example/pincode/{pincode}")
    def test_certificate_failure_uses_configured_fallback_with_tls_enabled(self):
        office = {"Name": "Test office", "State": "Telangana", "District": "Warangal", "Pincode": "506343"}
        with patch.object(pincode.requests, "get", side_effect=[requests.exceptions.SSLError(), self.response([{"Status": "Success", "PostOffice": [office]}])]) as get:
            self.assertEqual(pincode._fetch_from_india_post("506343"), [office])
            self.assertEqual(get.call_args.args[0], "https://directory.example/pincode/506343")
            self.assertNotIn("verify", get.call_args.kwargs)

    def test_malformed_success_is_not_invalid_pin(self):
        for record in ({"Status": "Success"}, {"Status": "Success", "PostOffice": [{}]}):
            with self.subTest(record=record), self.assertRaises(pincode.PincodeServiceUnavailable):
                pincode._post_offices_from(record, "pincode")

    def test_wrong_pin_response_is_unavailable(self):
        office = {"Name": "Test office", "State": "Telangana", "District": "Warangal", "Pincode": "500001"}
        with patch.object(pincode, "_get_json", return_value={"Status": "Success", "PostOffice": [office]}):
            with self.assertRaises(pincode.PincodeServiceUnavailable):
                pincode._fetch_from_india_post("506343")

    @override_settings(PINCODE_DIRECTORY_URL="https://directory.example/{prefix}.json")
    def test_expired_certificate_uses_mirror_and_caches_prefix(self):
        rows = [["Govindaraopet S.O", "506344", "SO", 1, "Warangal", "Telangana"]]
        with patch.object(pincode.cache, "get", return_value=None), patch.object(pincode.cache, "set") as store, patch.object(
            pincode.requests, "get", side_effect=[requests.exceptions.SSLError(), self.response(rows)]
        ) as get:
            offices = pincode._fetch_from_india_post("506344")
            self.assertEqual(offices[0]["Name"], "Govindaraopet")
            self.assertEqual(offices[0]["Pincode"], "506344")
            self.assertEqual(get.call_args.args[0], "https://directory.example/50.json")
            self.assertNotIn("verify", get.call_args.kwargs)
            store.assert_called_once()

    @override_settings(PINCODE_DIRECTORY_URL="https://directory.example/{prefix}.json")
    def test_malformed_mirror_is_unavailable(self):
        for rows in ([], [["Office", "600001", "SO", 1, "District", "State"]], [["Office"]]):
            with self.subTest(rows=rows), patch.object(pincode.cache, "get", return_value=None), patch.object(
                pincode.requests, "get", return_value=self.response(rows)
            ), self.assertRaises(pincode.PincodeServiceUnavailable):
                pincode._fetch_directory_mirror("506344")

    @override_settings(PINCODE_DIRECTORY_URL="https://directory.example/{prefix}.json")
    def test_cached_prefix_only_returns_requested_pin(self):
        rows = [["Other S.O", "506343", "SO", 1, "Warangal", "Telangana"]]
        with patch.object(pincode.cache, "get", return_value=rows), patch.object(pincode.requests, "get") as get:
            self.assertEqual(pincode._fetch_directory_mirror("506344"), [])
            get.assert_not_called()

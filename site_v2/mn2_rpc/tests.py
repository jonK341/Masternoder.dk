import json
import os
from unittest.mock import Mock, patch

from django.test import TestCase
from django.urls import reverse

from mn2_rpc.client import RPCConfigurationError, RPCUnavailable, call
from mn2_rpc.services import get_network_stats


class RPCClientTests(TestCase):
    @patch.dict(
        os.environ,
        {
            "RPC_HOST": "127.0.0.1",
            "RPC_PORT": "17645",
            "RPC_TIMEOUT": "0.5",
            "RPC_USER": "test-user",
            "RPC_PASSWORD": "test-password",
        },
    )
    @patch("mn2_rpc.client.http.client.HTTPConnection")
    def test_sends_basic_auth_to_loopback_for_allowlisted_method(self, connection_class):
        connection = connection_class.return_value
        response = Mock(status=200)
        response.read.return_value = b""

        def response_with_matching_id():
            request_payload = json.loads(connection.request.call_args.kwargs["body"])
            response.read.return_value = json.dumps(
                {"id": request_payload["id"], "result": {"blocks": 42}, "error": None}
            ).encode()
            return response

        connection.getresponse.side_effect = response_with_matching_id
        result = call("getblockchaininfo")

        self.assertEqual(result, {"blocks": 42})
        args, kwargs = connection_class.call_args
        self.assertEqual(args, ("127.0.0.1", 17645))
        self.assertEqual(kwargs["timeout"], 0.5)
        headers = connection.request.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "Basic dGVzdC11c2VyOnRlc3QtcGFzc3dvcmQ=")
        self.assertEqual(json.loads(connection.request.call_args.kwargs["body"])["method"], "getblockchaininfo")
        connection.close.assert_called_once()

    @patch.dict(
        os.environ,
        {
            "RPC_HOST": "80.240.23.110",
            "RPC_USER": "test-user",
            "RPC_PASSWORD": "test-password",
        },
    )
    def test_rejects_non_loopback_and_write_methods(self):
        with self.assertRaises(RPCConfigurationError):
            call("getblockchaininfo")
        with self.assertRaises(RPCConfigurationError):
            call("sendtoaddress")

    @patch("mn2_rpc.services.call", side_effect=RPCUnavailable("offline"))
    def test_offline_stats_return_safe_fallback(self, rpc_call):
        stats = get_network_stats()

        self.assertEqual(stats["status"], "Offline")
        self.assertFalse(stats["available"])
        self.assertIsNone(stats["block_height"])
        self.assertIsNone(stats["masternode_count"])
        self.assertEqual(rpc_call.call_count, 2)

    @patch("mn2site_config.views.get_network_stats")
    def test_home_loads_with_offline_network_stats(self, get_stats):
        get_stats.return_value = {
            "available": False,
            "status": "Offline",
            "chain": "Unavailable",
            "block_height": None,
            "masternode_count": None,
            "difficulty": None,
        }
        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Offline")
        self.assertContains(response, "Network status")

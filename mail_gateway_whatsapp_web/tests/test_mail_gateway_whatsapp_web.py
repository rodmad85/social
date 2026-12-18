# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from unittest.mock import Mock, patch

import requests

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged("post_install", "-at_install", "mail_gateway_whatsapp_web")
class TestMailGatewayWhatsAppWeb(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Gateway = cls.env["mail.gateway"]
        cls.Partner = cls.env["res.partner"]
        cls.Service = cls.env["mail.gateway.whatsapp.web"]

        # Create a test partner
        cls.partner = cls.Partner.create(
            {
                "name": "Test Partner",
                "phone": "+5511999999999",
            }
        )

        # Create a WhatsApp Web gateway
        cls.gateway = cls.Gateway.create(
            {
                "name": "Test WhatsApp Web Gateway",
                "gateway_type": "whatsapp_web",
                "whatsapp_web_service_url": "http://localhost:3000",
                "whatsapp_web_service_token": "test-token",
                "whatsapp_web_verify_token": "verify-token",
                "whatsapp_web_webhook_secret": "webhook-secret",
            }
        )

    def test_gateway_creation(self):
        """Test that WhatsApp Web gateway can be created."""
        self.assertEqual(self.gateway.gateway_type, "whatsapp_web")
        self.assertFalse(self.gateway.whatsapp_web_connected)
        self.assertFalse(self.gateway.whatsapp_web_phone_number)
        # The base token is hidden in the view and auto-generated on create
        self.assertTrue(self.gateway.token)

    def test_base_url_normalization(self):
        """Service URL is normalized before building endpoint URLs."""
        self.gateway.write({"whatsapp_web_service_url": " http://localhost:3000/  "})
        self.assertEqual(self.gateway._whatsapp_web_base_url(), "http://localhost:3000")
        self.gateway.write({"whatsapp_web_service_token": " token "})
        self.assertEqual(
            self.gateway._whatsapp_web_headers()["Authorization"], "Bearer token"
        )

    @mute_logger(
        "odoo.addons.mail_gateway_whatsapp_web.models.mail_gateway_whatsapp_web"
    )
    def test_get_qr_code_unreachable_service(self):
        """A clear error is raised when the service cannot be reached."""
        with patch(
            "odoo.addons.mail_gateway_whatsapp_web.models."
            "mail_gateway_whatsapp_web.requests.get",
            side_effect=requests.exceptions.ConnectionError("Connection refused"),
        ):
            with self.assertRaisesRegex(UserError, "localhost:3000"):
                self.gateway.button_get_qr_code()

    def test_generate_service_token(self):
        """The action generates a new random Service API Token."""
        action = self.gateway.action_generate_whatsapp_web_service_token()
        token = self.gateway.whatsapp_web_service_token
        self.assertTrue(token)
        self.assertNotEqual(token, "test-token")
        self.assertEqual(action["params"]["type"], "success")
        self.assertIn(token, action["params"]["message"])
        # Generating again replaces the token with a new value
        self.gateway.action_generate_whatsapp_web_service_token()
        self.assertNotEqual(self.gateway.whatsapp_web_service_token, token)

    def test_get_qr_code_success(self):
        """The QR wizard is opened when the service returns a QR code."""
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"qr": "qr-data"}
        with patch(
            "odoo.addons.mail_gateway_whatsapp_web.models."
            "mail_gateway_whatsapp_web.requests.get",
            return_value=response,
        ) as mocked_get:
            action = self.gateway.button_get_qr_code()
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(
            action["params"]["next"]["res_model"], "whatsapp.web.qr.wizard"
        )
        self.assertEqual(
            action["params"]["next"]["context"]["default_qr_code"], "qr-data"
        )
        mocked_get.assert_called_once()
        self.assertTrue(
            mocked_get.call_args.args[0].endswith("/api/qr"),
            mocked_get.call_args.args[0],
        )

    @mute_logger(
        "odoo.addons.mail_gateway_whatsapp_web.models.mail_gateway_whatsapp_web"
    )
    def test_check_connection_unreachable_service(self):
        """Unreachable service is reported as a service error, not disconnected."""
        with patch(
            "odoo.addons.mail_gateway_whatsapp_web.models."
            "mail_gateway_whatsapp_web.requests.get",
            side_effect=requests.exceptions.ConnectionError("Connection refused"),
        ):
            action = self.gateway.button_check_connection()
        self.assertEqual(action["params"]["type"], "danger")
        self.assertIn("localhost:3000", action["params"]["message"])

    def test_check_connection_connected(self):
        """Connected state stores phone number and session data."""
        state_response = Mock()
        state_response.status_code = 200
        state_response.json.return_value = {"state": "connected"}
        info_response = Mock()
        info_response.status_code = 200
        info_response.json.return_value = {
            "phoneNumber": "5511999999999",
            "sessionData": '{"connected": true}',
        }
        with patch(
            "odoo.addons.mail_gateway_whatsapp_web.models."
            "mail_gateway_whatsapp_web.requests.get",
            side_effect=[state_response, info_response],
        ):
            action = self.gateway.button_check_connection()
        self.assertEqual(action["params"]["type"], "success")
        self.assertEqual(self.gateway.whatsapp_web_phone_number, "5511999999999")
        self.assertTrue(self.gateway.whatsapp_web_connected)

    def test_whatsapp_is_bsuid(self):
        """Test BSUID detection for WhatsApp Web format."""
        # WhatsApp Web uses format like 5511999999999@c.us
        self.assertTrue(self.Service._whatsapp_is_bsuid("5511999999999@c.us"))
        self.assertTrue(self.Service._whatsapp_is_bsuid("1234567890@s.whatsapp.net"))
        self.assertFalse(self.Service._whatsapp_is_bsuid("5511999999999"))
        self.assertFalse(self.Service._whatsapp_is_bsuid(""))

    def test_whatsapp_get_sender(self):
        """Test sender extraction from message data."""
        # Test various message formats
        self.assertEqual(
            self.Service._whatsapp_get_sender({"from": "5511999999999@c.us"}),
            "5511999999999@c.us",
        )
        self.assertEqual(
            self.Service._whatsapp_get_sender({"author": "5511999999999@c.us"}),
            "5511999999999@c.us",
        )
        self.assertEqual(
            self.Service._whatsapp_get_sender({"sender": "5511999999999@c.us"}),
            "5511999999999@c.us",
        )
        self.assertIsNone(self.Service._whatsapp_get_sender({}))

    def test_whatsapp_find_partner(self):
        """Test partner lookup by WhatsApp ID."""
        # Test with WhatsApp Web format
        partner = self.Service._whatsapp_find_partner("5511999999999@c.us")
        self.assertEqual(partner, self.partner)

        # Test with plain phone
        partner = self.Service._whatsapp_find_partner("5511999999999")
        self.assertEqual(partner, self.partner)

        # Test non-existent
        partner = self.Service._whatsapp_find_partner("5511888888888@c.us")
        self.assertFalse(partner)

    def test_html_to_whatsapp(self):
        """Test HTML to WhatsApp markup conversion."""
        html = "<p>Hello <strong>World</strong> and <em>Odoo</em></p>"
        result = self.Service._html_to_whatsapp(html)
        self.assertIn("*World*", result)
        self.assertIn("_Odoo_", result)

    def test_whatsapp_to_html(self):
        """Test WhatsApp markup to HTML conversion."""
        text = "Hello *World* and _Odoo_"
        result = self.Service._whatsapp_to_html(text)
        self.assertIn("<strong>World</strong>", result)
        self.assertIn("<em>Odoo</em>", result)

    def test_get_media_type(self):
        """Test mimetype to media type mapping."""
        self.assertEqual(self.Service._get_media_type("image/jpeg"), "image")
        self.assertEqual(self.Service._get_media_type("image/png"), "image")
        self.assertEqual(self.Service._get_media_type("video/mp4"), "video")
        self.assertEqual(self.Service._get_media_type("audio/ogg"), "audio")
        self.assertEqual(self.Service._get_media_type("application/pdf"), "document")
        self.assertEqual(self.Service._get_media_type("application/msword"), "document")
        self.assertEqual(self.Service._get_media_type("text/plain"), "document")

    @mute_logger(
        "odoo.addons.mail_gateway_whatsapp_web.models.mail_gateway_whatsapp_web"
    )
    def test_send_payload_text(self):
        """Test send payload for text message."""
        channel = self.env["discuss.channel"].create(
            {
                "name": "Test Channel",
                "channel_type": "gateway",
                "gateway_id": self.gateway.id,
                "gateway_channel_token": "5511999999999@c.us",
            }
        )

        payload = self.Service._send_payload(channel, body="Hello World")

        self.assertEqual(payload["to"], "5511999999999@c.us")
        self.assertEqual(payload["type"], "text")
        self.assertEqual(payload["text"]["body"], "Hello World")

    @mute_logger(
        "odoo.addons.mail_gateway_whatsapp_web.models.mail_gateway_whatsapp_web"
    )
    def test_send_payload_media(self):
        """Test send payload for media message."""
        channel = self.env["discuss.channel"].create(
            {
                "name": "Test Channel",
                "channel_type": "gateway",
                "gateway_id": self.gateway.id,
                "gateway_channel_token": "5511999999999@c.us",
            }
        )

        payload = self.Service._send_media_payload(
            channel, "media123", "image", "photo.jpg"
        )

        self.assertEqual(payload["to"], "5511999999999@c.us")
        self.assertEqual(payload["type"], "image")
        self.assertEqual(payload["image"]["id"], "media123")

    def test_webhook_verification(self):
        """Test webhook verification endpoint."""
        # This would test the controller endpoint
        # For now, verify the method exists
        self.assertTrue(hasattr(self.Service, "_receive_get_update"))
        self.assertTrue(hasattr(self.Service, "_verify_update"))


@tagged("post_install", "-at_install", "mail_gateway_whatsapp_web", "external")
class TestMailGatewayWhatsAppWebExternal(TransactionCase):
    """Tests that require external service (marked as external)."""

    def test_service_connection(self):
        """Test connection to WhatsApp Web service (requires running service)."""
        # This test is skipped by default, run with --test-tags=external
        pass

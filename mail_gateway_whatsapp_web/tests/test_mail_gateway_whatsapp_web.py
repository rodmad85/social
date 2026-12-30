# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

import tempfile
import threading
from unittest.mock import Mock, patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.base.models.ir_mail_server import MailDeliveryException
from odoo.addons.mail_gateway_whatsapp_web.models import whatsapp_web_manager
from odoo.addons.mail_gateway_whatsapp_web.models.whatsapp_web_manager import (
    WhatsAppWebManager,
    jid_to_token,
    token_to_jid,
)

SERVICE_PATH = "odoo.addons.mail_gateway_whatsapp_web.models.mail_gateway_whatsapp_web"


@tagged("post_install", "-at_install", "mail_gateway_whatsapp_web")
class TestMailGatewayWhatsAppWeb(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Gateway = cls.env["mail.gateway"]
        cls.Partner = cls.env["res.partner"]
        cls.Service = cls.env["mail.gateway.whatsapp_web"]

        # Create a test partner
        cls.partner = cls.Partner.create(
            {
                "name": "Test Partner",
                "phone": "+5511999999999",
            }
        )

        # Create a WhatsApp Web gateway; base token is auto-generated
        cls.gateway = cls.Gateway.create(
            {
                "name": "Test WhatsApp Web Gateway",
                "gateway_type": "whatsapp_web",
            }
        )

    def setUp(self):
        super().setUp()
        self.gateway.write(
            {
                "whatsapp_web_phone_number": False,
                "whatsapp_web_session_data": False,
            }
        )

    @staticmethod
    def _fake_record(body="<p>Hello <strong>World</strong></p>", attachments=()):
        record = Mock()
        record.id = 42
        channel = Mock()
        channel.gateway_channel_token = "5511999999999@c.us"
        record.gateway_channel_id = channel
        record.mail_message_id = Mock(body=body, attachment_ids=list(attachments))
        record.sudo.return_value = record
        return record

    @staticmethod
    def _build_event(
        message_id="MSG1",
        phone="5511999999999",
        body="Hello *World*",
        timestamp=1760000000,
    ):
        from neonize.proto import Neonize_pb2 as NeonizeProto

        event = NeonizeProto.Message()
        event.Info.ID = message_id
        event.Info.Timestamp = timestamp
        event.Info.Pushname = "Alice"
        event.Info.MessageSource.Chat.User = phone
        event.Info.MessageSource.Chat.Server = "s.whatsapp.net"
        event.Info.MessageSource.Sender.User = phone
        event.Info.MessageSource.Sender.Server = "s.whatsapp.net"
        event.Info.MessageSource.IsFromMe = False
        event.Message.conversation = body
        return event

    def test_gateway_creation(self):
        """Test that WhatsApp Web gateway can be created."""
        self.assertEqual(self.gateway.gateway_type, "whatsapp_web")
        self.assertFalse(self.gateway.whatsapp_web_connected)
        self.assertFalse(self.gateway.whatsapp_web_phone_number)
        # The base token is hidden in the view and auto-generated on create
        self.assertTrue(self.gateway.token)

    @mute_logger(SERVICE_PATH)
    def test_get_qr_code_success(self):
        """The QR wizard is opened when neonize emits a QR code."""
        manager = Mock()
        manager.fetch_qr_code.return_value = ("qr-data", None)
        with patch(f"{SERVICE_PATH}.get_manager", return_value=manager):
            action = self.gateway.button_get_qr_code()
        manager.fetch_qr_code.assert_called_once_with(self.gateway, refresh=False)
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(
            action["params"]["next"]["res_model"], "whatsapp.web.qr.wizard"
        )
        self.assertEqual(action["params"]["next"]["views"], [[False, "form"]])
        self.assertEqual(
            action["params"]["next"]["context"]["default_qr_code"], "qr-data"
        )

    @mute_logger(SERVICE_PATH)
    def test_get_qr_code_error(self):
        """An explanatory error is raised when no QR code can be generated."""
        manager = Mock()
        manager.fetch_qr_code.return_value = (
            None,
            "Timed out waiting for the WhatsApp QR code.",
        )
        with patch(f"{SERVICE_PATH}.get_manager", return_value=manager):
            with self.assertRaisesRegex(UserError, "Timed out"):
                self.gateway.button_get_qr_code()

    def test_check_connection_connected(self):
        """Connected state stores phone number and session data."""
        manager = Mock()
        manager.connection_state.return_value = ("connected", None)
        manager.get_info.return_value = {
            "phoneNumber": "5511999999999",
            "sessionData": '{"connected": true}',
        }
        with patch(f"{SERVICE_PATH}.get_manager", return_value=manager):
            action = self.gateway.button_check_connection()
        self.assertEqual(action["params"]["type"], "success")
        self.assertEqual(self.gateway.whatsapp_web_phone_number, "5511999999999")
        self.assertTrue(self.gateway.whatsapp_web_connected)

    def test_check_connection_error(self):
        """Connection error from the manager is reported as danger."""
        manager = Mock()
        manager.connection_state.return_value = (
            None,
            "Could not connect to the WhatsApp servers: offline",
        )
        with patch(f"{SERVICE_PATH}.get_manager", return_value=manager):
            action = self.gateway.button_check_connection()
        self.assertEqual(action["params"]["type"], "danger")
        self.assertIn("offline", action["params"]["message"])

    def test_check_connection_unauthenticated(self):
        """An expired session clears the stored marker and phone."""
        self.gateway.write(
            {
                "whatsapp_web_phone_number": "5511999999999",
                "whatsapp_web_session_data": '{"connected": true}',
            }
        )
        manager = Mock()
        manager.connection_state.return_value = ("unauthenticated", None)
        with (
            patch(f"{SERVICE_PATH}.get_manager", return_value=manager),
            patch(
                "odoo.addons.mail_gateway_whatsapp_web.models.mail_gateway.get_manager",
                return_value=manager,
            ),
        ):
            action = self.gateway.button_check_connection()
        manager.stop_session.assert_called_once_with(
            self.gateway.id, logout=False, delete_session=True
        )
        self.assertEqual(action["params"]["type"], "warning")
        self.assertFalse(self.gateway.whatsapp_web_phone_number)
        self.assertFalse(self.gateway.whatsapp_web_session_data)

    def test_disconnect(self):
        """Disconnect logs out, removes the session and clears fields."""
        self.gateway.write(
            {
                "whatsapp_web_phone_number": "5511999999999",
                "whatsapp_web_session_data": '{"connected": true}',
            }
        )
        manager = Mock()
        with patch(
            "odoo.addons.mail_gateway_whatsapp_web.models.mail_gateway.get_manager",
            return_value=manager,
        ):
            action = self.gateway.button_disconnect_whatsapp_web()
        manager.stop_session.assert_called_once_with(
            self.gateway.id, logout=True, delete_session=True
        )
        self.assertEqual(action["params"]["type"], "success")
        self.assertFalse(self.gateway.whatsapp_web_phone_number)
        self.assertFalse(self.gateway.whatsapp_web_session_data)

    def test_wizard_qr_image(self):
        """The QR wizard computes a PNG image from the QR payload."""
        wizard = self.env["whatsapp.web.qr.wizard"].create(
            {"gateway_id": self.gateway.id, "qr_code": "test-qr-data"}
        )
        self.assertTrue(wizard.qr_code_image)

    def test_wizard_refresh_qr(self):
        """Refresh QR asks the client manager for a fresh QR code."""
        wizard = self.env["whatsapp.web.qr.wizard"].create(
            {"gateway_id": self.gateway.id, "qr_code": "old-qr"}
        )
        with patch.object(
            type(self.Service), "_fetch_qr_code", return_value=("new-qr", None)
        ) as fetch_mock:
            action = wizard.action_refresh_qr()
        fetch_mock.assert_called_once_with(wizard.gateway_id, refresh=True)
        self.assertEqual(action["views"], [[False, "form"]])
        self.assertEqual(wizard.qr_code, "new-qr")
        self.assertEqual(wizard.state, "waiting")

    def test_wizard_check_connection_connected(self):
        """Wizard marks connected and stores phone/session marker."""
        wizard = self.env["whatsapp.web.qr.wizard"].create(
            {"gateway_id": self.gateway.id, "qr_code": "qr"}
        )
        info = {"phoneNumber": "5511999999999", "sessionData": '{"ok": true}'}
        with (
            patch.object(
                type(self.Service),
                "_fetch_connection_state",
                return_value=("connected", None),
            ),
            patch.object(
                type(self.Service),
                "_fetch_service_info",
                return_value=(info, None),
            ),
        ):
            action = wizard.action_check_connection()
        self.assertEqual(action["params"]["type"], "success")
        self.assertEqual(wizard.state, "connected")
        self.assertEqual(self.gateway.whatsapp_web_phone_number, "5511999999999")
        self.assertEqual(self.gateway.whatsapp_web_session_data, '{"ok": true}')

    def test_wizard_check_connection_expired(self):
        """Wizard marks expired and clears stored connection values."""
        self.gateway.write(
            {
                "whatsapp_web_phone_number": "5511999999999",
                "whatsapp_web_session_data": '{"ok": true}',
            }
        )
        wizard = self.env["whatsapp.web.qr.wizard"].create(
            {"gateway_id": self.gateway.id, "qr_code": "qr"}
        )
        with patch.object(
            type(self.Service),
            "_fetch_connection_state",
            return_value=("unauthenticated", None),
        ):
            action = wizard.action_check_connection()
        self.assertEqual(action["params"]["type"], "warning")
        self.assertEqual(wizard.state, "expired")
        self.assertFalse(self.gateway.whatsapp_web_connected)

    def test_whatsapp_is_bsuid(self):
        """Test BSUID detection for WhatsApp Web format."""
        self.assertTrue(self.Service._whatsapp_is_bsuid("5511999999999@c.us"))
        self.assertTrue(self.Service._whatsapp_is_bsuid("1234567890@s.whatsapp.net"))
        self.assertFalse(self.Service._whatsapp_is_bsuid("5511999999999"))
        self.assertFalse(self.Service._whatsapp_is_bsuid(""))

    def test_whatsapp_get_sender(self):
        """Test sender extraction from message data."""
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
        partner = self.Service._whatsapp_find_partner("5511999999999@c.us")
        self.assertEqual(partner, self.partner)

        partner = self.Service._whatsapp_find_partner("5511999999999")
        self.assertEqual(partner, self.partner)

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
        self.assertEqual(self.Service._get_media_type("text/plain"), "document")

    def test_send_payload_text(self):
        """Test send payload helper for text message."""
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

    def test_send_payload_media(self):
        """Test send payload helper for media message."""
        channel = self.env["discuss.channel"].create(
            {
                "name": "Test Media Channel",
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

    def test_send_text_uses_neonize(self):
        """Outgoing text is sent through the neonize manager."""
        record = self._fake_record()
        response = Mock()
        response.ID = "OUT-1"
        manager = Mock()
        manager.send_text.return_value = response
        with patch(f"{SERVICE_PATH}.get_manager", return_value=manager):
            self.Service._send(self.gateway, record)
        manager.send_text.assert_called_once()
        args = manager.send_text.call_args.args
        self.assertEqual(args[0], self.gateway)
        self.assertEqual(args[1], "5511999999999@c.us")
        self.assertIn("*World*", args[2])
        record.write.assert_called_with(
            {
                "notification_status": "sent",
                "failure_reason": False,
                "gateway_message_id": "OUT-1",
            }
        )

    def test_send_media_uses_neonize(self):
        """Outgoing attachments are sent through the neonize manager."""
        attachment = Mock()
        attachment.raw = b"image-bytes"
        attachment.name = "photo.jpg"
        attachment.mimetype = "image/jpeg"
        record = self._fake_record(body=False, attachments=[attachment])
        response = Mock()
        response.ID = "OUT-2"
        manager = Mock()
        manager.send_media.return_value = response
        with patch(f"{SERVICE_PATH}.get_manager", return_value=manager):
            self.Service._send(self.gateway, record)
        manager.send_media.assert_called_once_with(
            self.gateway,
            "5511999999999@c.us",
            b"image-bytes",
            "image",
            filename="photo.jpg",
            mimetype="image/jpeg",
        )
        manager.send_text.assert_not_called()
        record.write.assert_called_with(
            {
                "notification_status": "sent",
                "failure_reason": False,
                "gateway_message_id": "OUT-2",
            }
        )

    @mute_logger(SERVICE_PATH)
    def test_send_error_writes_exception(self):
        """Send failures are recorded on the notification."""
        record = self._fake_record(body="<p>Hello</p>")
        manager = Mock()
        manager.send_text.side_effect = RuntimeError("client disconnected")
        with patch(f"{SERVICE_PATH}.get_manager", return_value=manager):
            self.Service._send(self.gateway, record)
        call_args = record.write.call_args[0][0]
        self.assertEqual(call_args["notification_status"], "exception")
        self.assertEqual(call_args["failure_type"], "unknown")
        # The failure reason now includes the session state for diagnosis.
        self.assertTrue(call_args["failure_reason"].startswith("client disconnected"))
        self.assertIn("[session_state=", call_args["failure_reason"])

    @mute_logger(SERVICE_PATH)
    def test_send_error_raise_exception(self):
        """Raise exception mode raises MailDeliveryException."""
        record = self._fake_record(body="<p>Hello</p>")
        manager = Mock()
        manager.send_text.side_effect = RuntimeError("client disconnected")
        with patch(f"{SERVICE_PATH}.get_manager", return_value=manager):
            with self.assertRaises(MailDeliveryException):
                self.Service._send(self.gateway, record, raise_exception=True)

    def test_extract_neonize_text_event(self):
        """A neonize text event is converted into an update dict."""
        event = self._build_event()
        payload = self.Service._extract_neonize_payload(event.Message, event.Info)
        self.assertEqual(payload["type"], "text")
        self.assertEqual(payload["body"], "Hello *World*")

    def test_extract_neonize_location_and_contact(self):
        """Location and contact protobufs are mapped to update payloads."""
        from neonize.proto import Neonize_pb2 as NeonizeProto

        event = NeonizeProto.Message()
        event.Info.ID = "LOC1"
        event.Info.Timestamp = 1760000000
        event.Message.locationMessage.degreesLatitude = -23.5
        event.Message.locationMessage.degreesLongitude = -46.6
        payload = self.Service._extract_neonize_payload(event.Message, event.Info)
        self.assertEqual(payload["type"], "location")
        self.assertEqual(payload["location"]["latitude"], -23.5)
        self.assertEqual(payload["location"]["longitude"], -46.6)

        event = NeonizeProto.Message()
        event.Info.ID = "CONTACT1"
        event.Info.Timestamp = 1760000000
        event.Message.contactMessage.displayName = "John Doe"
        payload = self.Service._extract_neonize_payload(event.Message, event.Info)
        self.assertEqual(payload["type"], "contacts")
        self.assertEqual(payload["contacts"][0]["name"]["formatted_name"], "John Doe")

    def test_receive_neonize_text_message(self):
        """Incoming neonize messages are posted into Discuss."""
        event = self._build_event(message_id="IN1", body="Hello *World*")
        self.Service._receive_neonize_message(self.gateway, event)
        channel = self.env["discuss.channel"].search(
            [
                ("gateway_id", "=", self.gateway.id),
                ("gateway_channel_token", "=", "5511999999999@c.us"),
            ],
            limit=1,
        )
        self.assertTrue(channel)
        message = channel.message_ids.filtered(lambda m: "Hello" in (m.body or ""))
        self.assertTrue(message)
        self.assertIn("<strong>World</strong>", message[-1].body)
        self.assertEqual(message[-1].gateway_type, "whatsapp_web")

    def test_receive_neonize_media_message(self):
        """Incoming media is downloaded with neonize and attached."""
        from neonize.proto import Neonize_pb2 as NeonizeProto

        event = NeonizeProto.Message()
        event.Info.ID = "IMG1"
        event.Info.Timestamp = 1760000000
        event.Info.MessageSource.Chat.User = "5511999999999"
        event.Info.MessageSource.Chat.Server = "s.whatsapp.net"
        event.Info.MessageSource.Sender.User = "5511999999999"
        event.Info.MessageSource.Sender.Server = "s.whatsapp.net"
        event.Info.MessageSource.IsFromMe = False
        event.Message.imageMessage.caption = "Photo caption"
        event.Message.imageMessage.mimetype = "image/jpeg"
        client = Mock()
        client.download_any.return_value = b"fake-jpeg-bytes"
        self.Service._receive_neonize_message(self.gateway, event, client=client)
        client.download_any.assert_called_once()
        channel = self.env["discuss.channel"].search(
            [
                ("gateway_id", "=", self.gateway.id),
                ("gateway_channel_token", "=", "5511999999999@c.us"),
            ],
            limit=1,
        )
        self.assertTrue(channel)
        message = channel.message_ids.filtered(
            lambda m: "Photo caption" in (m.body or "")
        )
        self.assertTrue(message)
        self.assertTrue(message[-1].attachment_ids)
        self.assertEqual(message[-1].attachment_ids[0].name, "IMG1.jpg")

    @mute_logger(SERVICE_PATH)
    def test_receive_neonize_message_from_me_uses_contact_channel(self):
        """Messages sent by us (IsFromMe) must land in the contact's channel,
        not in a separate channel based on our own number."""
        # 1. Contact sends us a message first → channel created with contact's token
        event_in = self._build_event(
            message_id="IN1", body="Oi", phone="5511999999999"
        )
        self.Service._receive_neonize_message(self.gateway, event_in)
        contact_channel = self.env["discuss.channel"].search(
            [
                ("gateway_id", "=", self.gateway.id),
                ("gateway_channel_token", "=", "5511999999999@c.us"),
            ],
            limit=1,
        )
        self.assertTrue(contact_channel, "Contact channel should exist")

        # 2. We send a message to the contact (IsFromMe=True).
        #    Chat is the contact (recipient), Sender is our own number.
        event_out = self._build_event(
            message_id="OUT1", body="Olá", phone="5511888888888"
        )
        # Override: Chat = contact (recipient), Sender = our own number, IsFromMe = True
        event_out.Info.MessageSource.Chat.User = "5511999999999"
        event_out.Info.MessageSource.Chat.Server = "s.whatsapp.net"
        event_out.Info.MessageSource.Sender.User = "5511888888888"
        event_out.Info.MessageSource.Sender.Server = "s.whatsapp.net"
        event_out.Info.MessageSource.IsFromMe = True
        event_out.Info.Pushname = "Me"
        event_out.Message.conversation = "Olá"

        self.Service._receive_neonize_message(self.gateway, event_out)

        # Message should be posted on the SAME contact channel, not a separate one.
        self.assertEqual(
            len(contact_channel.message_ids),
            2,
            "Both messages should be on the contact channel",
        )
        out_message = contact_channel.message_ids.filtered(
            lambda m: "Olá" in (m.body or "")
        )
        self.assertTrue(out_message, "Our sent message should be on contact channel")

        # No separate channel should have been created for our own number.
        own_channels = self.env["discuss.channel"].search(
            [
                ("gateway_id", "=", self.gateway.id),
                ("gateway_channel_token", "=", "5511888888888@c.us"),
            ]
        )
        self.assertFalse(
            own_channels, "No separate channel should be created for our own number"
        )


@tagged("post_install", "-at_install", "mail_gateway_whatsapp_web")
class TestWhatsAppWebManager(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Gateway = cls.env["mail.gateway"]
        cls.gateway = cls.Gateway.create(
            {
                "name": "Manager Test Gateway",
                "gateway_type": "whatsapp_web",
            }
        )

    def test_jid_token_conversion(self):
        """JID and Odoo channel token conversions round-trip."""
        from neonize.utils.jid import build_jid

        jid = build_jid("5511999999999", "s.whatsapp.net")
        token = jid_to_token(jid)
        self.assertEqual(token, "5511999999999@c.us")
        converted = token_to_jid(token)
        self.assertEqual(converted.User, "5511999999999")
        # O token sempre usa @c.us, então o JID convertido também usa c.us
        self.assertEqual(converted.Server, "c.us")

    def test_connection_state_disconnected(self):
        """A gateway without a session marker reports disconnected."""
        manager = WhatsAppWebManager()
        state, error = manager.connection_state(self.gateway)
        self.assertEqual(state, "disconnected")
        self.assertIsNone(error)

    def test_session_lifecycle_and_qr(self):
        """Manager starts a neonize client, returns its QR and stops it."""
        tmpdir = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmpdir, True))
        created = []

        class FakeEvent:
            def __init__(self):
                self.qr_callback = None
                self.handlers = {}

            def __call__(self, event):
                def decorator(func):
                    self.handlers[event] = func
                    return func

                return decorator

            def qr(self, func):
                self.qr_callback = func

        class FakeClient:
            def __init__(self, path, new_device=False):
                self.path = path
                self.new_device = new_device
                self.event = FakeEvent()
                self.started = threading.Event()
                self.release = threading.Event()
                self.stop_called = False
                self.logout_called = False
                self.sent = []
                created.append(self)

            def connect(self):
                self.started.set()
                self.release.wait(timeout=10)

            def stop(self):
                self.stop_called = True
                self.release.set()

            def logout(self):
                self.logout_called = True

            def send_message(self, to, message):
                self.sent.append((to, message))
                response = Mock()
                response.ID = "OUT-1"
                return response

        manager = WhatsAppWebManager()
        manager._sessions_dir = lambda: tmpdir
        with patch.object(whatsapp_web_manager, "NewClient", FakeClient):
            session = manager.ensure_session(self.gateway)
            self.assertEqual(len(created), 1)
            client = created[0]
            self.assertTrue(client.started.wait(2))
            self.assertEqual(client.path, manager.session_path(self.gateway.id))
            self.assertTrue(client.new_device)
            self.assertEqual(session.state, "connecting")

            # QR callback stores the QR text and updates the state
            client.event.qr_callback(client, b"qr-string")
            self.assertEqual(session.state, "qr")
            self.assertEqual(session.qr, "qr-string")
            qr, error = manager.fetch_qr_code(self.gateway)
            self.assertEqual(qr, "qr-string")
            self.assertIsNone(error)

            # Sending text uses the connected client
            session.state = "connected"
            response = manager.send_text(self.gateway, "5511999999999@c.us", "Hello")
            self.assertEqual(response.ID, "OUT-1")
            self.assertEqual(len(client.sent), 1)
            self.assertEqual(client.sent[0][0].User, "5511999999999")
            self.assertEqual(client.sent[0][1], "Hello")

            # Stopping logs out and removes the session from memory
            manager.stop_session(self.gateway.id, logout=True, delete_session=True)
            self.assertTrue(client.stop_called)
            self.assertTrue(client.logout_called)
            self.assertIsNone(manager.get_session(self.gateway.id))


@tagged("post_install", "-at_install", "mail_gateway_whatsapp_web")
class TestWhatsAppWebGroupSubject(TransactionCase):
    """Testes para obtenção e importação de nomes de grupos do WhatsApp Web."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Gateway = cls.env["mail.gateway"]
        cls.Channel = cls.env["discuss.channel"]
        cls.gateway = cls.Gateway.create(
            {
                "name": "Group Subject Test Gateway",
                "gateway_type": "whatsapp_web",
            }
        )

    def _make_group_info(self, jid, name):
        """Criar um objeto GroupInfo simulado do neonize 0.13+.

        O GroupName é um protobuf message com campo Name.
        """
        gi = Mock()
        gi.JID = jid
        gn = Mock()
        gn.Name = name
        gi.GroupName = gn
        return gi

    def _make_client_with_get_group_info(self, jid, name):
        client = Mock()
        info = self._make_group_info(jid, name)
        client.get_group_info.return_value = info
        return client

    def _make_client_with_joined_groups(self, groups):
        client = Mock()
        client.get_joined_groups.return_value = groups
        return client

    def _connect_session(self, manager, client):
        """Forçar a sessão do gateway como conectada com o client dado."""
        session = manager.get_session(self.gateway.id)
        if session is None:
            session = manager._sessions[self.gateway.id] = manager._WhatsAppWebSession(
                self.gateway.id, self.gateway.env.cr.dbname,
                manager.session_path(self.gateway.id), new_device=False,
            )
        session.client = client
        session.state = "connected"
        return session

    def test_read_group_name(self):
        """O método _read_group_name deve extrair GroupName do GroupInfo."""
        from odoo.addons.mail_gateway_whatsapp_web.models.mail_gateway_whatsapp_web import (
            MailGatewayWhatsappWebService,
        )
        gi = self._make_group_info("1234567890@g.us", "Meu Grupo")
        self.assertEqual(
            MailGatewayWhatsappWebService._read_group_name(gi), "Meu Grupo"
        )

    def test_read_group_name_fallbacks(self):
        """_read_group_name deve tentar aliases quando GroupName não existir."""
        from odoo.addons.mail_gateway_whatsapp_web.models.mail_gateway_whatsapp_web import (
            MailGatewayWhatsappWebService,
        )
        # Testa fallback para GroupTopic.Topic
        gi = Mock()
        gi.GroupName = None
        gt = Mock()
        gt.Topic = "Grupo via subject"
        gi.GroupTopic = gt
        self.assertEqual(
            MailGatewayWhatsappWebService._read_group_name(gi), "Grupo via subject"
        )
        # Testa fallback para name direto (string simples, não protobuf)
        # Usa classe simples ao invés de Mock para evitar auto-criação de atributos
        class SimpleGroupInfo:
            GroupName = None
            GroupTopic = None
            name = "Grupo via name"
            subject = None
        gi2 = SimpleGroupInfo()
        self.assertEqual(
            MailGatewayWhatsappWebService._read_group_name(gi2), "Grupo via name"
        )
        # Testa fallback para subject direto
        class SimpleGroupInfo2:
            GroupName = None
            GroupTopic = None
            name = None
            subject = "Grupo via subject attr"
        gi3 = SimpleGroupInfo2()
        self.assertEqual(
            MailGatewayWhatsappWebService._read_group_name(gi3), "Grupo via subject attr"
        )
        self.assertIsNone(
            MailGatewayWhatsappWebService._read_group_name(None)
        )

    def test_get_group_subject_via_get_group_info(self):
        """get_group_subject deve usar get_group_info quando disponível."""
        from odoo.addons.mail_gateway_whatsapp_web.models.whatsapp_web_manager import (
            WhatsAppWebManager,
        )
        manager = WhatsAppWebManager()
        client = self._make_client_with_get_group_info(
            "1234567890@g.us", "Grupo Teste"
        )
        self._connect_session(manager, client)
        subject = manager.get_group_subject(self.gateway, "1234567890@g.us")
        self.assertEqual(subject, "Grupo Teste")
        client.get_group_info.assert_called_once()

    def test_get_group_subject_via_joined_groups(self):
        """get_group_subject deve usar get_joined_groups como fallback."""
        from odoo.addons.mail_gateway_whatsapp_web.models.whatsapp_web_manager import (
            WhatsAppWebManager,
        )
        manager = WhatsAppWebManager()
        gi = self._make_group_info("1234567890@g.us", "Grupo Via Joined")
        client = self._make_client_with_joined_groups([gi])
        # Remover get_group_info para forçar o caminho via joined_groups
        del client.get_group_info
        self._connect_session(manager, client)
        subject = manager.get_group_subject(self.gateway, "1234567890@g.us")
        self.assertEqual(subject, "Grupo Via Joined")
        client.get_joined_groups.assert_called_once()

    def test_get_group_subject_not_connected(self):
        """get_group_subject deve retornar None quando não conectado."""
        from odoo.addons.mail_gateway_whatsapp_web.models.whatsapp_web_manager import (
            WhatsAppWebManager,
        )
        manager = WhatsAppWebManager()
        subject = manager.get_group_subject(self.gateway, "1234567890@g.us")
        self.assertIsNone(subject)

    def test_list_groups(self):
        """list_groups deve retornar a lista de grupos via get_joined_groups."""
        from odoo.addons.mail_gateway_whatsapp_web.models.whatsapp_web_manager import (
            WhatsAppWebManager,
        )
        manager = WhatsAppWebManager()
        gi1 = self._make_group_info("111@g.us", "Grupo Um")
        gi2 = self._make_group_info("222@g.us", "Grupo Dois")
        client = self._make_client_with_joined_groups([gi1, gi2])
        self._connect_session(manager, client)
        groups = manager.list_groups(self.gateway)
        self.assertEqual(len(groups), 2)
        jids = [g["jid"] for g in groups]
        self.assertIn("111@g.us", jids)
        self.assertIn("222@g.us", jids)
        names = [g["name"] for g in groups]
        self.assertIn("Grupo Um", names)
        self.assertIn("Grupo Dois", names)

    def test_import_whatsapp_web_group_names(self):
        """button_import_whatsapp_web_group_names deve atualizar canais de grupo."""
        # Criar um canal de grupo existente com nome placeholder
        channel = self.Channel.create(
            {
                "name": "Grupo do WhatsApp (1234567890)",
                "channel_type": "gateway",
                "gateway_id": self.gateway.id,
                "gateway_channel_token": "1234567890@g.us",
            }
        )
        manager = Mock()
        manager.list_groups.return_value = [
            {"jid": "1234567890@g.us", "name": "Nome Real do Grupo"}
        ]
        with patch(
            "odoo.addons.mail_gateway_whatsapp_web.models.mail_gateway.get_manager",
            return_value=manager,
        ):
            action = self.gateway.button_import_whatsapp_web_group_names()
        channel = self.Channel.browse(channel.id)
        self.assertEqual(channel.name, "Nome Real do Grupo")
        self.assertEqual(channel.whatsapp_group_subject, "Nome Real do Grupo")
        manager.list_groups.assert_called_once_with(self.gateway)
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(action["params"]["type"], "success")


@tagged("post_install", "-at_install", "mail_gateway_whatsapp_web", "external")
class TestMailGatewayWhatsAppWebExternal(TransactionCase):
    """Tests that require a real WhatsApp connection (marked as external)."""

    def test_service_connection(self):
        # Skipped by default; run with --test-tags=external when a phone is
        # available to scan the QR code.
        pass

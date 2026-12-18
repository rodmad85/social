# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import base64
import hashlib
import hmac
import logging
import re
import traceback
from datetime import datetime
from io import StringIO

import requests
from markupsafe import Markup

from odoo import api, models
from odoo.http import request
from odoo.tools import html2plaintext, plaintext2html

from odoo.addons.base.models.ir_mail_server import MailDeliveryException

_logger = logging.getLogger(__name__)

# Text formatting of the whatsapp clients, and its html counterpart.
WHATSAPP_MARKERS = {"*": "strong", "_": "em", "~": "s", "```": "code"}
HTML_TAGS = {
    "b": "*",
    "strong": "*",
    "i": "_",
    "em": "_",
    "s": "~",
    "del": "~",
    "code": "```",
}
MARKED_TEXT = r"(?<!\w){0}(\S(?:.*?\S)?){0}(?!\w)"
HTML_TAG = re.compile(r"(<a\b[^>]*>.*?</a>|<[^>]+>)", re.DOTALL)


class MailGatewayWhatsappWebService(models.AbstractModel):
    _inherit = "mail.gateway.abstract"
    _name = "mail.gateway.whatsapp.web"
    _description = "WhatsApp Web Gateway services"

    def _receive_get_update(self, bot_data, req, **kwargs):
        """Handle webhook verification from WhatsApp Web service."""
        gateway = self.env["mail.gateway"].sudo().browse(bot_data["id"])
        if kwargs.get("verify_token") != gateway.whatsapp_web_verify_token:
            return None
        gateway.integrated_webhook_state = "integrated"
        response = request.make_response(kwargs.get("challenge"))
        response.status_code = 200
        return response

    def _set_webhook(self, gateway):
        """Set webhook URL in the WhatsApp Web service."""
        gateway.integrated_webhook_state = "pending"

    def _verify_update(self, bot_data, kwargs):
        """Verify webhook signature from WhatsApp Web service."""
        signature = request.httprequest.headers.get("x-whatsapp-signature")
        if not signature:
            return False
        webhook_secret = bot_data.get("webhook_secret", "").encode()
        if not webhook_secret:
            return False
        hex_dig = hmac.new(
            webhook_secret,
            request.httprequest.data,
            hashlib.sha256,
        ).hexdigest()
        return f"sha256={hex_dig}" == signature

    @api.model
    def _whatsapp_is_bsuid(self, identifier):
        """Return whether identifier is a WhatsApp Web user ID (contains @)."""
        identifier = str(identifier or "")
        return bool(identifier) and "@" in identifier

    @api.model
    def _whatsapp_get_sender(self, data):
        """Return the sender identifier from message data."""
        return data.get("from") or data.get("author") or data.get("sender")

    @api.model
    def _whatsapp_get_recipient(self, data):
        """Return the recipient identifier from status data."""
        return data.get("to") or data.get("recipient")

    @api.model
    def _whatsapp_find_partner(self, identifier):
        """Find a partner by phone number or WhatsApp ID."""
        identifier = str(identifier or "")
        if not identifier:
            return self.env["res.partner"]
        if self._whatsapp_is_bsuid(identifier):
            # WhatsApp Web uses format like 5511999999999@c.us
            phone = identifier.split("@")[0]
            return self.env["res.partner"].search(
                [("phone_sanitized", "=", "+" + phone)], limit=1
            )
        partner = self.env["res.partner"].search(
            [("phone_sanitized", "=", "+" + identifier)], limit=1
        )
        if not partner:
            partner = self.env["res.partner"].search(
                [("phone_sanitized", "=", identifier)], limit=1
            )
        return partner

    def _whatsapp_get_contact(self, identifier, update):
        """Return the matching contact entry from a webhook value."""
        for contact in update.get("contacts", []):
            contact_id = contact.get("wa_id") or contact.get("id")
            if contact_id == identifier:
                return contact
        return {}

    def _whatsapp_get_channel_name(self, gateway, token, update, author=None):
        """Return the display name of a WhatsApp conversation."""
        if author is None:
            author = self._get_author(gateway, update)
        if author and author._name == "res.partner":
            return author.name
        contact = self._whatsapp_get_contact(token, update)
        profile = contact.get("profile") or {}
        name = profile.get("name") or profile.get("pushname") or profile.get("username")
        if not name and author:
            name = author.name
        return name or str(token)

    def _get_channel_vals(self, gateway, token, update):
        result = super()._get_channel_vals(gateway, token, update)
        author = self._get_author(gateway, update)
        result["name"] = self._whatsapp_get_channel_name(
            gateway, token, update, author=author
        )
        return result

    def _receive_update(self, gateway, update):
        """Process incoming updates from WhatsApp Web service."""
        if not update:
            return
        messages = update.get("messages", [])
        for message in messages:
            if message.get("fromMe"):
                # Skip our own messages
                continue
            token = self._whatsapp_get_sender(message)
            if not token:
                _logger.warning(
                    "Ignoring WhatsApp Web message %s without sender",
                    message.get("id"),
                )
                continue
            chat = self._get_channel(gateway, token, update, force_create=True)
            if not chat:
                continue
            self._process_update(chat, message, update)

        # Handle status updates (delivered, read, etc.)
        for status in update.get("statuses", []):
            recipient_id = self._whatsapp_get_recipient(status)
            if not recipient_id:
                continue
            chat_id = gateway._get_channel_id(recipient_id)
            if not chat_id:
                continue
            self._process_update_status(chat_id, status)

    def _process_update_status(self, chat_id, status_info):
        notification = (
            self.env["mail.notification"]
            .sudo()
            .search(
                [
                    ("gateway_message_id", "=", status_info.get("id", "")),
                    ("gateway_channel_id", "=", chat_id),
                ]
            )
        )
        if not notification:
            return
        status = status_info.get("status", "")
        if status == "failed":
            errors = [
                f"[{error.get('code', 'unknown')}] "
                f"{error.get('title', error.get('details', 'Unknown error'))}"
                for error in status_info.get("errors", [])
            ]
            notification.write(
                {
                    "failure_type": "unknown",
                    "notification_status": "exception",
                    "failure_reason": "\n".join(errors) or "Message failed",
                }
            )
            notification.mail_message_id._notify_message_notification_update()

    def _whatsapp_to_html(self, body):
        """Turn the text markers of an incoming body into html tags."""
        if not body:
            return Markup()
        parts = HTML_TAG.split(plaintext2html(body))
        for index in range(0, len(parts), 2):
            for marker, tag in WHATSAPP_MARKERS.items():
                parts[index] = re.sub(
                    MARKED_TEXT.format(re.escape(marker)),
                    rf"<{tag}>\1</{tag}>",
                    parts[index],
                    flags=re.DOTALL,
                )
        return Markup("".join(parts))

    def _process_update(self, chat, message, value):
        chat.ensure_one()
        body = ""
        attachments = []

        # Handle text messages
        if message.get("type") in ("chat", "text") and message.get("body"):
            body = message.get("body")

        # Handle media messages
        media_types = ["image", "video", "audio", "document", "sticker"]
        for key in media_types:
            if message.get("type") == key and message.get("mediaKey"):
                media_data = self._download_media(
                    chat.gateway_id,
                    message.get("mediaKey"),
                    message.get("mediaType", key),
                )
                if media_data:
                    filename = message.get("fileName", f"{message['id']}.{key}")
                    attachment_info = {}
                    if key == "audio" or message.get("mediaType") == "audio":
                        attachment_info["voice"] = True
                    if message.get("caption"):
                        body += message.get("caption", "")
                    attachments.append((filename, media_data, attachment_info))

        body = self._whatsapp_to_html(body) if body else Markup()

        # Handle location
        if message.get("type") == "location" and message.get("location"):
            loc = message["location"]
            body += Markup(
                '<a target="_blank" href="https://www.google.com/'
                'maps/search/?api=1&query=%s,%s">Location</a>'
            ) % (loc.get("latitude", 0), loc.get("longitude", 0))

        # Handle contacts
        if message.get("type") == "contacts" and message.get("contacts"):
            for contact in message["contacts"]:
                name = contact.get("name", {}).get("formatted_name", "Contact")
                body += Markup("<br/>Contact: %s") % name

        if len(body) > 0 or attachments:
            author = self._get_author(chat.gateway_id, value)
            if author._name == "mail.guest":
                chat = chat.with_user(self.env.ref("base.public_user").id).with_context(
                    guest=author
                )
            new_message = chat.sudo().message_post(
                body=body,
                author_id=author and author._name == "res.partner" and author.id,
                gateway_type="whatsapp_web",
                date=datetime.fromtimestamp(int(message.get("timestamp", 0))),
                subtype_xmlid="mail.mt_comment",
                message_type="comment",
                attachments=attachments,
            )
            self._post_process_message(new_message, chat)

            # Handle reply to message
            quoted_msg = message.get("quotedMsg") or message.get("quoted_message")
            if quoted_msg and quoted_msg.get("id"):
                related_message = (
                    self.env["mail.notification"]
                    .search(
                        [
                            ("gateway_channel_id", "=", chat.id),
                            ("gateway_message_id", "=", quoted_msg["id"]),
                        ]
                    )
                    .mail_message_id
                )
                if related_message:
                    new_message.parent_id = related_message.id
                    if related_message.gateway_message_id:
                        new_related_message = (
                            self.env[related_message.gateway_message_id.model]
                            .browse(related_message.gateway_message_id.res_id)
                            .with_context(mail_gateway_sync_no_notify=True)
                            .message_post(
                                body=body,
                                author_id=author
                                and author._name == "res.partner"
                                and author.id,
                                gateway_type="whatsapp_web",
                                date=datetime.fromtimestamp(
                                    int(message.get("timestamp", 0))
                                ),
                                subtype_xmlid="mail.mt_comment",
                                message_type="comment",
                                attachments=attachments,
                            )
                        )
                        self._post_process_reply(related_message)
                        new_message.gateway_message_id = new_related_message
                        gateway_thread_data = new_message.sudo().gateway_thread_data
                        new_message._bus_send_store(
                            new_message,
                            {"gateway_thread_data": gateway_thread_data},
                        )

    def _download_media(self, gateway, media_key, media_type):
        """Download media from WhatsApp Web service."""
        try:
            response = requests.post(
                f"{gateway._whatsapp_web_base_url()}/api/download-media",
                headers=gateway._whatsapp_web_headers(),
                json={"mediaKey": media_key, "mediaType": media_type},
                timeout=30,
            )
            response.raise_for_status()
            return response.content
        except Exception as exc:
            _logger.error("Failed to download media: %s", exc)
            return None

    def _send(
        self,
        gateway,
        record,
        auto_commit=False,
        raise_exception=False,
        parse_mode=False,
    ):
        message = False
        try:
            # Send attachments first
            for attachment in record.mail_message_id.attachment_ids:
                media_id = self._upload_media(gateway, attachment)
                if media_id:
                    response = requests.post(
                        f"{gateway._whatsapp_web_base_url()}/api/send-media",
                        headers=gateway._whatsapp_web_headers(),
                        json=self._send_media_payload(
                            record.gateway_channel_id,
                            media_id,
                            self._get_media_type(attachment.mimetype),
                            attachment.name,
                        ),
                        timeout=30,
                    )
                    response.raise_for_status()
                    message = response.json()

            # Send text message
            body = self._get_message_body(record)
            if body:
                response = requests.post(
                    f"{gateway._whatsapp_web_base_url()}/api/send-message",
                    headers=gateway._whatsapp_web_headers(),
                    json=self._send_payload(record.gateway_channel_id, body=body),
                    timeout=30,
                )
                response.raise_for_status()
                message = response.json()
        except Exception as exc:
            buff = StringIO()
            traceback.print_exc(file=buff)
            _logger.error(buff.getvalue())
            if raise_exception:
                raise MailDeliveryException(
                    self.env._("Unable to send the WhatsApp Web message")
                ) from exc
            else:
                _logger.warning("Issue sending message with id %s: %s", record.id, exc)
                record.sudo().write(
                    {
                        "notification_status": "exception",
                        "failure_reason": str(exc),
                        "failure_type": "unknown",
                    }
                )
        if message:
            record.sudo().write(
                {
                    "notification_status": "sent",
                    "failure_reason": False,
                    "gateway_message_id": message.get("id", ""),
                }
            )
        # Note: auto_commit is handled by the caller framework, not directly here

    def _get_media_type(self, mimetype):
        """Map mimetype to WhatsApp media type."""
        if mimetype.startswith("image/"):
            return "image"
        elif mimetype.startswith("video/"):
            return "video"
        elif mimetype.startswith("audio/"):
            return "audio"
        elif mimetype == "application/pdf":
            return "document"
        elif mimetype in [
            "application/msword",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.ms-excel",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/vnd.ms-powerpoint",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ]:
            return "document"
        return "document"

    def _upload_media(self, gateway, attachment):
        """Upload media to WhatsApp Web service."""
        try:
            b64_content = base64.b64encode(attachment.raw).decode()
            response = requests.post(
                f"{gateway._whatsapp_web_base_url()}/api/upload-media",
                headers=gateway._whatsapp_web_headers(),
                json={
                    "fileName": attachment.name,
                    "mimetype": attachment.mimetype,
                    "data": b64_content,
                },
                timeout=60,
            )
            response.raise_for_status()
            return response.json().get("mediaId")
        except Exception as exc:
            _logger.error("Failed to upload media: %s", exc)
            return None

    def _html_to_whatsapp(self, body):
        """Turn the html formatting of an outgoing body into text markers."""
        if not body:
            return ""
        pattern = rf"</?({'|'.join(HTML_TAGS)})\b[^>]*>"
        return html2plaintext(
            re.sub(pattern, lambda tag: HTML_TAGS[tag.group(1).lower()], body)
        )

    def _send_payload(
        self,
        channel,
        body=False,
        media_id=False,
        media_type=False,
        media_name=False,
    ):
        template_model = self.env.get("mail.whatsapp.template")
        whatsapp_template = None
        if template_model:
            template_id = self.env.context.get("whatsapp_template_id")
            whatsapp_template = (
                template_model.browse(template_id)
                if template_id
                else template_model.browse()
            )
        if body:
            payload = {
                "to": channel.gateway_channel_token,
                "type": "text",
            }
            if whatsapp_template:
                template = whatsapp_template.with_context(gateway_channel_id=channel.id)
                payload["type"] = "template"
                payload["template"] = {
                    "name": template.template_name,
                    "language": {
                        "policy": "deterministic",
                        "code": template.language,
                    },
                }
                components = template.prepare_value_to_send()
                if components:
                    payload["template"]["components"] = components
            else:
                payload["text"] = {
                    "preview_url": False,
                    "body": self._html_to_whatsapp(body),
                }
            return payload
        if media_id:
            return {
                "to": channel.gateway_channel_token,
                "type": media_type,
                media_type: {
                    "id": media_id,
                    "filename": media_name if media_type == "document" else None,
                },
            }

    def _send_media_payload(self, channel, media_id, media_type, media_name):
        payload = {
            "to": channel.gateway_channel_token,
            "type": media_type,
            media_type: {"id": media_id},
        }
        if media_type == "document" and media_name:
            payload[media_type]["filename"] = media_name
        return payload

    def _get_author(self, gateway, update):
        messages = update.get("messages") or []
        author_id = self._whatsapp_get_sender(messages[0]) if messages else False
        if author_id:
            gateway_partner = (
                self.env["res.partner.gateway.channel"]
                .sudo()
                .search(
                    [
                        ("gateway_id", "=", gateway.id),
                        ("gateway_token", "=", str(author_id)),
                    ],
                    limit=1,
                )
            )
            if gateway_partner:
                return gateway_partner.partner_id
            partner = self._whatsapp_find_partner(author_id)
            if partner:
                self.env["res.partner.gateway.channel"].create(
                    {
                        "name": gateway.name,
                        "partner_id": partner.id,
                        "gateway_id": gateway.id,
                        "gateway_token": str(author_id),
                    }
                )
                return partner
            guest = self.env["mail.guest"].search(
                [
                    ("gateway_id", "=", gateway.id),
                    ("gateway_token", "=", str(author_id)),
                ],
                limit=1,
            )
            if guest:
                return guest
            author_vals = self._get_author_vals(gateway, author_id, update)
            if author_vals:
                return self.env["mail.guest"].sudo().create(author_vals)
        return False

    def _get_author_vals(self, gateway, author_id, update):
        contact = self._whatsapp_get_contact(author_id, update)
        if contact:
            profile = contact.get("profile", {})
            return {
                "name": profile.get("name") or profile.get("pushname") or "Anonymous",
                "gateway_id": gateway.id,
                "gateway_token": str(author_id),
            }
        return {
            "name": "Anonymous",
            "gateway_id": gateway.id,
            "gateway_token": str(author_id),
        }

    def _fetch_qr_code(self, gateway):
        """Retrieve the QR code from the WhatsApp Web service.

        Return a tuple ``(qr_code, error_message)`` where ``error_message`` is
        a user-friendly explanation when the QR code cannot be retrieved.
        """
        gateway.ensure_one()
        base_url = gateway._whatsapp_web_base_url()
        if not base_url:
            return None, gateway.env._(
                "The WhatsApp Web Service URL is not configured. "
                "Set it before requesting a QR code."
            )
        if not gateway.whatsapp_web_service_token:
            return None, gateway.env._(
                "The Service API Token is not configured. "
                "Set it before requesting a QR code."
            )
        try:
            response = requests.get(
                f"{base_url}/api/qr",
                headers=gateway._whatsapp_web_headers(),
                timeout=10,
            )
        except requests.exceptions.RequestException as exc:
            _logger.error("Failed to reach WhatsApp Web service: %s", exc)
            return None, gateway.env._(
                "Could not reach the WhatsApp Web service at %(url)s. "
                "Check that the service is running and that the URL is correct. "
                "Details: %(error)s",
                url=base_url,
                error=exc,
            )
        if response.status_code == 404:
            return None, gateway.env._(
                "The WhatsApp Web service at %(url)s is running, but the QR code "
                "is not available yet. Wait a few seconds and try again.",
                url=base_url,
            )
        try:
            response.raise_for_status()
        except requests.exceptions.HTTPError as exc:
            _logger.error("Failed to get QR code: %s", exc)
            return None, gateway.env._(
                "The WhatsApp Web service at %(url)s returned an error "
                "(HTTP %(status)s) while generating the QR code.",
                url=base_url,
                status=response.status_code,
            )
        try:
            payload = response.json()
        except ValueError as exc:
            _logger.error("Invalid QR code response from service: %s", exc)
            return None, gateway.env._(
                "The WhatsApp Web service returned an invalid response."
            )
        qr = payload.get("qr") if isinstance(payload, dict) else None
        if not qr:
            return None, gateway.env._(
                "The WhatsApp Web service did not return a QR code. "
                "Wait a few seconds and try again."
            )
        return qr, None

    def _get_qr_code(self, gateway):
        """Get QR code from WhatsApp Web service."""
        qr, _error = self._fetch_qr_code(gateway)
        return qr

    def _fetch_connection_state(self, gateway):
        """Retrieve the connection state from the WhatsApp Web service.

        Return a tuple ``(state, error_message)``.
        """
        gateway.ensure_one()
        base_url = gateway._whatsapp_web_base_url()
        if not base_url:
            return None, gateway.env._(
                "The WhatsApp Web Service URL is not configured."
            )
        if not gateway.whatsapp_web_service_token:
            return None, gateway.env._("The Service API Token is not configured.")
        try:
            response = requests.get(
                f"{base_url}/api/state",
                headers=gateway._whatsapp_web_headers(),
                timeout=10,
            )
        except requests.exceptions.RequestException as exc:
            _logger.error("Failed to reach WhatsApp Web service: %s", exc)
            return None, gateway.env._(
                "Could not reach the WhatsApp Web service at %(url)s. "
                "Check that the service is running and that the URL is correct. "
                "Details: %(error)s",
                url=base_url,
                error=exc,
            )
        try:
            response.raise_for_status()
        except requests.exceptions.HTTPError as exc:
            _logger.error("Failed to get connection state: %s", exc)
            return None, gateway.env._(
                "The WhatsApp Web service at %(url)s returned an error "
                "(HTTP %(status)s) while checking the connection.",
                url=base_url,
                status=response.status_code,
            )
        try:
            payload = response.json()
        except ValueError as exc:
            _logger.error("Invalid state response from service: %s", exc)
            return None, gateway.env._(
                "The WhatsApp Web service returned an invalid state response."
            )
        state = payload.get("state") if isinstance(payload, dict) else None
        if not state:
            return None, gateway.env._(
                "The WhatsApp Web service did not report a connection state."
            )
        return state, None

    def _get_connection_state(self, gateway):
        """Get connection state from WhatsApp Web service."""
        state, _error = self._fetch_connection_state(gateway)
        return state or "unreachable"

    def _fetch_service_info(self, gateway):
        """Retrieve account information from the WhatsApp Web service.

        Return a tuple ``(info, error_message)``.
        """
        gateway.ensure_one()
        base_url = gateway._whatsapp_web_base_url()
        if not base_url or not gateway.whatsapp_web_service_token:
            return None, gateway.env._(
                "The WhatsApp Web service is not properly configured."
            )
        try:
            response = requests.get(
                f"{base_url}/api/info",
                headers=gateway._whatsapp_web_headers(),
                timeout=10,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            _logger.warning("Failed to get WhatsApp Web service info: %s", exc)
            return None, str(exc)
        if not isinstance(payload, dict):
            return None, gateway.env._(
                "The WhatsApp Web service returned an invalid info response."
            )
        return payload, None

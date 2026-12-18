# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging
import mimetypes
import re
import time
import traceback
from datetime import datetime
from io import StringIO

from markupsafe import Markup

from odoo import api, models
from odoo.tools import html2plaintext, plaintext2html

from odoo.addons.base.models.ir_mail_server import MailDeliveryException

from .whatsapp_web_manager import WhatsAppWebError, get_manager, jid_to_token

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

MIMETYPE_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "video/mp4": ".mp4",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "application/pdf": ".pdf",
}

NEONIZE_MEDIA_FIELDS = {
    "imageMessage": "image",
    "videoMessage": "video",
    "audioMessage": "audio",
    "documentMessage": "document",
    "stickerMessage": "sticker",
}

NEONIZE_WRAPPER_FIELDS = (
    "ephemeralMessage",
    "viewOnceMessage",
    "viewOnceMessageV2",
    "viewOnceMessageV2Extension",
    "documentWithCaptionMessage",
    "editedMessage",
)


class MailGatewayWhatsappWebService(models.AbstractModel):
    _inherit = "mail.gateway.abstract"
    _name = "mail.gateway.whatsapp_web"
    _description = "WhatsApp Web Gateway services"

    # ------------------------------------------------------------------
    # Incoming neonize events
    # ------------------------------------------------------------------
    @api.model
    def _normalize_timestamp(self, value):
        """Normalize a neonize timestamp to Unix seconds."""
        try:
            timestamp = int(value or 0)
        except (TypeError, ValueError):
            timestamp = 0
        if timestamp <= 0:
            return int(time.time())
        if timestamp > 10**17:
            timestamp //= 10**9
        elif timestamp > 10**14:
            timestamp //= 10**6
        elif timestamp > 10**11:
            timestamp //= 10**3
        return timestamp

    @api.model
    def _unwrap_neonize_message(self, message):
        """Unwrap ephemeral/view-once wrappers around a WhatsApp message."""
        for _i in range(5):
            unwrapped = False
            for field_name in NEONIZE_WRAPPER_FIELDS:
                if message.HasField(field_name):
                    wrapper = getattr(message, field_name)
                    if hasattr(wrapper, "message") and wrapper.HasField("message"):
                        message = wrapper.message
                        unwrapped = True
                        break
            if not unwrapped:
                break
        return message

    @api.model
    def _neonize_media_filename(self, info, media_field, media_type, mimetype):
        filename = getattr(media_field, "fileName", "") or getattr(
            media_field, "title", ""
        )
        if filename:
            return filename
        extension = MIMETYPE_EXTENSIONS.get(mimetype)
        if not extension and mimetype:
            guessed = mimetypes.guess_extension(mimetype) or ""
            if guessed == ".jpe":
                guessed = ".jpg"
            extension = guessed
        if not extension:
            extension = f".{media_type}"
        identifier = getattr(info, "ID", "") or "media"
        return f"{identifier}{extension}"

    @api.model
    def _extract_neonize_payload(self, raw_message, info, client=None):
        """Convert a neonize protobuf Message into an update dict."""
        message = self._unwrap_neonize_message(raw_message)
        payload = {"type": "text", "body": ""}
        field_names = {field.name for field, _value in message.ListFields()}
        context_info = None

        if "conversation" in field_names or message.conversation:
            payload["body"] = message.conversation
        elif "extendedTextMessage" in field_names:
            extended = message.extendedTextMessage
            payload["body"] = extended.text
            context_info = extended.contextInfo
        else:
            media_type = None
            for proto_field, kind in NEONIZE_MEDIA_FIELDS.items():
                if proto_field in field_names:
                    media_field = getattr(message, proto_field)
                    media_type = kind
                    context_info = media_field.contextInfo
                    caption = getattr(media_field, "caption", "") or ""
                    mimetype = getattr(media_field, "mimetype", "") or ""
                    media_bytes = None
                    if client is not None:
                        try:
                            media_bytes = client.download_any(raw_message)
                        except Exception as exc:
                            _logger.warning(
                                "Could not download WhatsApp media for %s: %s",
                                getattr(info, "ID", ""),
                                exc,
                            )
                            if raw_message is not message:
                                try:
                                    media_bytes = client.download_any(message)
                                except Exception:
                                    media_bytes = None
                    payload = {
                        "type": media_type,
                        "body": "",
                        "caption": caption,
                        "mimetype": mimetype,
                        "fileName": self._neonize_media_filename(
                            info, media_field, media_type, mimetype
                        ),
                        "media_bytes": media_bytes,
                    }
                    break

            if media_type is None:
                if "locationMessage" in field_names:
                    location = message.locationMessage
                    payload = {
                        "type": "location",
                        "body": "",
                        "location": {
                            "latitude": location.degreesLatitude,
                            "longitude": location.degreesLongitude,
                        },
                    }
                elif "contactMessage" in field_names:
                    contact = message.contactMessage
                    context_info = contact.contextInfo
                    payload = {
                        "type": "contacts",
                        "body": "",
                        "contacts": [
                            {
                                "name": {
                                    "formatted_name": contact.displayName or "Contact"
                                }
                            }
                        ],
                    }
                elif "contactsArrayMessage" in field_names:
                    contacts_array = message.contactsArrayMessage
                    context_info = contacts_array.contextInfo
                    payload = {
                        "type": "contacts",
                        "body": "",
                        "contacts": [
                            {
                                "name": {
                                    "formatted_name": contact.displayName or "Contact"
                                }
                            }
                            for contact in contacts_array.contacts
                        ],
                    }
                else:
                    body = ""
                    try:
                        from neonize.utils import extract_text

                        body = extract_text(message)
                    except Exception:
                        body = ""
                    payload = {"type": "text", "body": body or ""}

        if context_info is not None and getattr(context_info, "stanzaID", ""):
            payload["quotedMsg"] = {"id": context_info.stanzaID}
        return payload

    @api.model
    def _receive_neonize_message(self, gateway, event, client=None):
        """Receive a live message from the neonize client and post it."""
        gateway.ensure_one()
        info = getattr(event, "Info", None)
        raw_message = getattr(event, "Message", None)
        if info is None or raw_message is None:
            return
        source = info.MessageSource
        if source.IsFromMe:
            return
        sender_jid = source.Sender
        if not getattr(sender_jid, "User", ""):
            sender_jid = source.SenderAlt
        sender_token = jid_to_token(sender_jid)
        if not sender_token:
            _logger.warning(
                "Ignoring WhatsApp Web message %s without sender",
                getattr(info, "ID", ""),
            )
            return
        chat_token = jid_to_token(source.Chat)
        channel_token = chat_token if source.IsGroup and chat_token else sender_token
        payload = self._extract_neonize_payload(raw_message, info, client=client)
        pushname = getattr(info, "Pushname", "") or ""
        message = {
            "id": getattr(info, "ID", "") or "",
            "from": sender_token,
            "to": chat_token or sender_token,
            "timestamp": self._normalize_timestamp(getattr(info, "Timestamp", 0)),
            "fromMe": bool(source.IsFromMe),
            "type": payload.get("type", "text"),
            "body": payload.get("body", ""),
        }
        for key in (
            "caption",
            "mimetype",
            "fileName",
            "media_bytes",
            "location",
            "contacts",
            "quotedMsg",
        ):
            if payload.get(key) is not None:
                message[key] = payload[key]
        update = {
            "messages": [message],
            "contacts": [
                {
                    "wa_id": sender_token,
                    "profile": {"name": pushname or sender_token},
                }
            ],
        }
        chat = self._get_channel(gateway, channel_token, update, force_create=True)
        if not chat:
            return
        self._process_update(chat, message, update)

    # ------------------------------------------------------------------
    # Helpers used by incoming updates
    # ------------------------------------------------------------------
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
        """Return the matching contact entry from an update payload."""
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
        """Process an incoming WhatsApp update dictionary."""
        if not update:
            return
        for message in update.get("messages", []):
            if message.get("fromMe"):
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

        # Handle media messages downloaded by neonize.
        for key in ("image", "video", "audio", "document", "sticker"):
            if message.get("type") != key:
                continue
            media_data = message.get("media_bytes")
            if not media_data:
                continue
            filename = message.get("fileName") or (
                f"{message.get('id', 'media')}.{key}"
            )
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
            if author and author._name == "mail.guest":
                chat = chat.with_user(self.env.ref("base.public_user").id).with_context(
                    guest=author
                )
            timestamp = self._normalize_timestamp(message.get("timestamp", 0))
            new_message = (
                chat.sudo()
                .with_context(no_gateway_notification=True)
                .message_post(
                    body=body,
                    author_id=author and author._name == "res.partner" and author.id,
                    gateway_type="whatsapp_web",
                    date=datetime.fromtimestamp(timestamp),
                    subtype_xmlid="mail.mt_comment",
                    message_type="comment",
                    attachments=attachments,
                )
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
                                date=datetime.fromtimestamp(timestamp),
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

    # ------------------------------------------------------------------
    # Outgoing messages
    # ------------------------------------------------------------------
    @staticmethod
    def _send_response_message_id(response):
        if not response:
            return ""
        message_id = getattr(response, "ID", None) or getattr(response, "id", None)
        return str(message_id) if message_id else ""

    def _send(
        self,
        gateway,
        record,
        auto_commit=False,
        raise_exception=False,
        parse_mode=False,
    ):
        message_id = False
        manager = get_manager()
        channel = record.gateway_channel_id
        token = channel.gateway_channel_token
        try:
            # Send attachments first
            for attachment in record.mail_message_id.attachment_ids:
                response = manager.send_media(
                    gateway,
                    token,
                    attachment.raw,
                    self._get_media_type(attachment.mimetype or ""),
                    filename=attachment.name,
                    mimetype=attachment.mimetype,
                )
                message_id = self._send_response_message_id(response) or message_id

            # Send text message
            body = self._get_message_body(record)
            if body:
                text = self._html_to_whatsapp(body)
                if text:
                    response = manager.send_text(gateway, token, text)
                    message_id = self._send_response_message_id(response) or message_id
        except Exception as exc:
            buff = StringIO()
            traceback.print_exc(file=buff)
            _logger.error(buff.getvalue())
            if raise_exception:
                raise MailDeliveryException(
                    self.env._("Unable to send the WhatsApp Web message")
                ) from exc
            _logger.warning("Issue sending message with id %s: %s", record.id, exc)
            record.sudo().write(
                {
                    "notification_status": "exception",
                    "failure_reason": str(exc),
                    "failure_type": "unknown",
                }
            )
        if message_id:
            record.sudo().write(
                {
                    "notification_status": "sent",
                    "failure_reason": False,
                    "gateway_message_id": message_id,
                }
            )

    def _get_media_type(self, mimetype):
        """Map mimetype to WhatsApp media type."""
        mimetype = mimetype or ""
        if mimetype.startswith("image/"):
            return "image"
        if mimetype.startswith("video/"):
            return "video"
        if mimetype.startswith("audio/"):
            return "audio"
        return "document"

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
        return False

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

    # ------------------------------------------------------------------
    # QR / connection state (delegated to the neonize manager)
    # ------------------------------------------------------------------
    def _fetch_qr_code(self, gateway, refresh=False):
        """Return a tuple ``(qr_code, error_message)`` from neonize."""
        try:
            return get_manager().fetch_qr_code(gateway, refresh=refresh)
        except WhatsAppWebError as exc:
            return None, str(exc)
        except Exception as exc:
            _logger.exception("Failed to generate WhatsApp Web QR code")
            return None, gateway.env._(
                "Could not generate the WhatsApp Web QR code: %s", exc
            )

    def _get_qr_code(self, gateway):
        """Get the current QR code from the WhatsApp Web client."""
        qr, _error = self._fetch_qr_code(gateway)
        return qr

    def _fetch_connection_state(self, gateway):
        """Return a tuple ``(state, error_message)`` for the gateway."""
        try:
            return get_manager().connection_state(gateway)
        except WhatsAppWebError as exc:
            return None, str(exc)
        except Exception as exc:
            _logger.exception("Failed to read WhatsApp Web connection state")
            return None, gateway.env._(
                "Could not check the WhatsApp Web connection: %s", exc
            )

    def _get_connection_state(self, gateway):
        state, _error = self._fetch_connection_state(gateway)
        return state or "unreachable"

    def _fetch_service_info(self, gateway):
        """Return account information for a connected gateway."""
        try:
            info = get_manager().get_info(gateway)
        except WhatsAppWebError as exc:
            return None, str(exc)
        except Exception as exc:
            _logger.warning("Failed to get WhatsApp Web info: %s", exc)
            return None, str(exc)
        if not info:
            return None, gateway.env._("The WhatsApp Web gateway is not connected.")
        return info, None

    def _set_webhook(self, gateway):
        """WhatsApp Web is a direct connection and has no webhook."""
        gateway.integrated_webhook_state = False

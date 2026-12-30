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

from odoo import api, Command, fields, models
from odoo.exceptions import UserError
from odoo.tools import html2plaintext, plaintext2html

from odoo.addons.base.models.ir_mail_server import MailDeliveryException

from .whatsapp_web_manager import WhatsAppWebError, get_manager, jid_to_token

try:
    from odoo.addons.mail_gateway_whatsapp_chatter.models.mail_whatsapp_chatter_link import (
        MailWhatsappChatterLink,
    )
except ImportError:
    MailWhatsappChatterLink = None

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
        # Verificar se a mensagem é da conta conectada (IsFromMe).
        # Em vez de ignorar totalmente, vamos processar a mensagem mas
        # verificar se já foi recebida para evitar duplicatas.
        is_from_me = bool(source.IsFromMe)
        if is_from_me:
            _logger.debug(
                "Processing WhatsApp Web message %s sent by me (IsFromMe)",
                getattr(info, "ID", ""),
            )
        # Prefer SenderAlt when available: WhatsApp Web sometimes reports the
        # Sender with a @lid (linked device) JID instead of the real @c.us
        # phone JID. SenderAlt usually carries the canonical @c.us JID.
        sender_jid = source.SenderAlt if getattr(source.SenderAlt, "User", "") else source.Sender
        if not getattr(sender_jid, "User", ""):
            sender_jid = source.Sender
        sender_token = jid_to_token(sender_jid)
        if not sender_token:
            _logger.warning(
                "Ignoring WhatsApp Web message %s without sender",
                getattr(info, "ID", ""),
            )
            return
        chat_token = jid_to_token(source.Chat)
        is_group = bool(source.IsGroup) and bool(chat_token)

        _logger.info(
            "WhatsApp Web incoming message %s: sender=%s chat=%s is_group=%s "
            "IsFromMe=%s",
            getattr(info, "ID", ""),
            sender_token,
            chat_token,
            is_group,
            bool(source.IsFromMe),
        )
        # Debug: log raw JIDs for IsFromMe messages to diagnose routing issues
        if is_from_me:
            _logger.debug(
                "IsFromMe debug: raw Chat JID User=%s Server=%s | raw Sender JID "
                "User=%s Server=%s | SenderAlt User=%s Server=%s | "
                "chat_token=%s sender_token=%s",
                getattr(source.Chat, "User", None),
                getattr(source.Chat, "Server", None),
                getattr(source.Sender, "User", None),
                getattr(source.Sender, "Server", None),
                getattr(source.SenderAlt, "User", None),
                getattr(source.SenderAlt, "Server", None),
                chat_token,
                sender_token,
            )

        # Ignore WhatsApp status updates (status@broadcast): they are not
        # regular chat messages and must not create channels or appear as
        # messages from a contact named "status@broadcast".
        if chat_token == "status@broadcast":
            _logger.debug(
                "Ignoring WhatsApp Web status update %s from %s",
                getattr(info, "ID", ""),
                sender_token,
            )
            return

        # Determine the channel that will receive the message:
        # - WhatsApp groups  → their own channel (token = group JID @g.us).
        # - Messages from connected account  → channel based on recipient (chat_token),
        #   so they appear in the proper conversation rather than all in one channel.
        # - Messages from other contacts  → channel based on sender (sender_token),
        #   maintaining original behavior for incoming messages.
        if is_group:
            # Groups keep their own JID (@g.us).  Never normalize @g.us to @c.us.
            channel_token = chat_token
        elif is_from_me:
            # Messages from the connected account: use recipient (chat_token)
            # so they're distributed across conversations, not consolidated in one channel.
            # Normalize to @c.us so the token matches the one used when the contact
            # sent us a message (or when we sent via Odoo), preventing a separate
            # channel from being created for our own messages.
            channel_token = self._normalize_whatsapp_token_cus(chat_token)
        else:
            # Messages from other contacts: use sender_token (maintains original behavior)
            channel_token = sender_token

        # Fetch the WhatsApp group subject so the channel is named after the
        # group instead of the sender of the first message.
        group_subject = None
        if is_group:
            group_subject = self._get_group_subject(client, source.Chat)
            _logger.info(
                "WhatsApp Web group %s subject=%s", channel_token, group_subject
            )
            # Se não conseguiu obter o subject do grupo, usar um nome padrão
            # para que o canal não fique com o nome de um participante
            if not group_subject:
                group_subject = f"Grupo do WhatsApp ({chat_token.split('@')[0]})"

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

        # Build the update payload.
        # For groups, the channel contact profile name is the group subject
        # (used to name the channel).
        # For messages from the connected account (IsFromMe), the contact in
        # the update must be the recipient (chat_token) so the channel is named
        # after the person we're talking to, not after ourselves.
        # For incoming messages, the contact is the sender.
        if is_from_me and not is_group:
            contact_wa_id = chat_token or sender_token
            # Usa o push name configurado no gateway se definido, senão o
            # número do destinatário (para não mostrar nosso próprio número).
            contact_name = (
                gateway.whatsapp_web_push_name
                or (chat_token.split("@")[0] if chat_token else sender_token)
            )
        else:
            contact_wa_id = sender_token
            contact_name = group_subject if is_group else (pushname or sender_token)

        update = {
            "messages": [message],
            "contacts": [
                {
                    "wa_id": contact_wa_id,
                    "profile": {
                        "name": contact_name,
                        "pushname": pushname,
                    },
                }
            ],
        }

        # For IsFromMe messages, try to find an existing contact channel using
        # multiple token formats before creating a new one.  This prevents our
        # own sent messages from landing in a separate channel when the
        # chat_token arrives in a different format (e.g. @lid, bare digits,
        # @s.whatsapp.net) than the one used when the contact first messaged us.
        if is_from_me and not is_group:
            digits = re.sub(r"\D", "", chat_token or "")
            candidate_tokens = []
            if channel_token:
                candidate_tokens.append(channel_token)
            if digits:
                candidate_tokens.append(digits)
                candidate_tokens.append(f"{digits}@c.us")
                candidate_tokens.append(f"{digits}@s.whatsapp.net")
            # Deduplicate preserving order
            seen = set()
            candidate_tokens = [
                t for t in candidate_tokens if not (t in seen or seen.add(t))
            ]
            found_channel = False
            for cand in candidate_tokens:
                cand_channel = gateway.env["discuss.channel"].sudo().search(
                    [
                        ("gateway_channel_token", "=", cand),
                        ("gateway_id", "=", gateway.id),
                    ],
                    limit=1,
                )
                if cand_channel:
                    channel = cand_channel
                    channel_token = cand
                    found_channel = True
                    _logger.info(
                        "WhatsApp Web IsFromMe message %s: reusing existing "
                        "contact channel %s via token %s",
                        getattr(info, "ID", ""),
                        channel.id,
                        cand,
                    )
                    break
            if not found_channel:
                # Fallback: buscar canal pelo parceiro vinculado ao gateway.
                # O parceiro do destinatário (chat_token) já pode estar
                # vinculado ao gateway com o token correto (@c.us), mesmo que
                # o WhatsApp reporte o chat em um formato diferente (@lid,
                # bare digits, etc.). Isso mapeia diferentes JIDs do mesmo
                # contato para o mesmo discuss.channel.
                partner = self._whatsapp_find_partner(digits or chat_token or "")
                if partner:
                    partner_link = (
                        gateway.env["res.partner.gateway.channel"]
                        .sudo()
                        .search(
                            [
                                ("partner_id", "=", partner.id),
                                ("gateway_id", "=", gateway.id),
                            ],
                            limit=1,
                        )
                    )
                    if partner_link and partner_link.gateway_token:
                        partner_channel = gateway.env["discuss.channel"].sudo().search(
                            [
                                ("gateway_channel_token", "=", partner_link.gateway_token),
                                ("gateway_id", "=", gateway.id),
                            ],
                            limit=1,
                        )
                        if partner_channel:
                            channel = partner_channel
                            channel_token = partner_link.gateway_token
                            found_channel = True
                            _logger.info(
                                "WhatsApp Web IsFromMe message %s: reusing existing "
                                "contact channel %s via partner %s token %s",
                                getattr(info, "ID", ""),
                                channel.id,
                                partner.id,
                                partner_link.gateway_token,
                            )
            if not found_channel:
                chat = self._get_channel(gateway, channel_token, update, force_create=True)
        else:
            chat = self._get_channel(gateway, channel_token, update, force_create=True)
        # Log whether channel was found or created, for IsFromMe diagnosis
        existing = (
            gateway.env["discuss.channel"]
            .sudo()
            .search(
                [
                    ("gateway_channel_token", "=", channel_token),
                    ("gateway_id", "=", gateway.id),
                ],
                limit=1,
            )
        )
        _logger.info(
            "WhatsApp Web message %s: channel=%s (token=%s, name=%s, "
            "pre_existing=%s, gateway_id=%s)",
            getattr(info, "ID", ""),
            chat.id if chat else None,
            channel_token,
            chat.name if chat else None,
            bool(existing),
            existing.gateway_id.id if existing else None,
        )

        # Para mensagens IsFromMe, corrigir o nome do canal se estiver
        # errado (ex: criado anteriormente com o nome do remetente em vez
        # do nome do destinatário/contato).
        if is_from_me and not is_group and chat and existing:
            contact_digits = re.sub(r"\D", "", chat_token or "")
            contact_name_from_token = contact_digits or chat_token
            if chat.name and (
                chat.name == f"WhatsApp {sender_token.split('@')[0]}"
                or chat.name == sender_token.split("@")[0]
            ):
                chat.sudo().write({"name": contact_name_from_token})
                _logger.info(
                    "Canal %s renomeado de '%s' para '%s' (mensagem IsFromMe)",
                    chat.id,
                    chat.name,
                    contact_name_from_token,
                )

        if not chat:
            _logger.warning(
                "Could not find or create channel for WhatsApp Web message %s "
                "from %s (channel_token=%s)",
                getattr(info, "ID", ""),
                sender_token,
                channel_token,
            )
            return

        # Se o canal de grupo foi criado e agora temos o subject, atualizar o nome
        # e salvar o subject para uso futuro (ex: wizard de atualização)
        if is_group and chat:
            vals = {}
            if group_subject and chat.name != group_subject:
                vals["name"] = group_subject
                _logger.info(
                    "Canal do grupo %s renomeado para '%s'",
                    channel_token,
                    group_subject,
                )
            if group_subject and chat.whatsapp_group_subject != group_subject:
                vals["whatsapp_group_subject"] = group_subject
            if vals:
                try:
                    chat.sudo().write(vals)
                except Exception as exc:
                    _logger.warning(
                        "Não foi possível atualizar canal do grupo %s: %s",
                        channel_token,
                        exc,
                    )

        try:
            self._process_update(chat, message, update)
        except Exception:
            _logger.exception(
                "Failed to process WhatsApp Web message %s on channel %s "
                "(token=%s)",
                getattr(info, "ID", ""),
                chat.id,
                channel_token,
            )
            raise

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
        """Find a partner by phone number or WhatsApp ID.

        Searches first by ``phone_sanitized``, then falls back to the raw
        ``phone`` and ``mobile`` fields, since some partners may have been
        created without sanitizing the phone number (``phone_sanitized``
        empty).
        """
        identifier = str(identifier or "")
        if not identifier:
            return self.env["res.partner"]
        Partner = self.env["res.partner"]

        def _search_by_fields(phone_value):
            """Search partner by phone_sanitized / phone / mobile."""
            phone_digits = re.sub(r"\D", "", phone_value or "")
            if not phone_digits:
                return Partner
            # Domínio OR: encontra o partner em qualquer um dos campos
            # phone_sanitized, phone ou mobile, com ou without prefixo '+'.
            domain = [
                "|", "|", "|", "|", "|",
                ("phone_sanitized", "=", "+" + phone_digits),
                ("phone_sanitized", "=", phone_digits),
                ("phone", "=", "+" + phone_digits),
                ("phone", "=", phone_digits),
                ("mobile", "=", "+" + phone_digits),
                ("mobile", "=", phone_digits),
            ]
            return Partner.search(domain, limit=1)

        if self._whatsapp_is_bsuid(identifier):
            # WhatsApp Web uses format like 5511999999999@c.us
            phone = identifier.split("@")[0]
            partner = _search_by_fields(phone)
            if partner:
                return partner
            partner = Partner.search(
                [("phone_sanitized", "=", "+" + phone)], limit=1
            )
            return partner
        partner = _search_by_fields(identifier)
        if partner:
            return partner
        partner = Partner.search(
            [("phone_sanitized", "=", "+" + identifier)], limit=1
        )
        if not partner:
            partner = Partner.search(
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
        """Return the display name of a WhatsApp conversation.

        For WhatsApp groups (tokens ending in ``@g.us``) the channel is named
        after the group subject (from the contact profile) instead of the
        sender of the first message.
        """
        if author is None:
            author = self._get_author(gateway, update)
        # Groups use @g.us server: name the channel after the group subject.
        # The contact profile name is already set to the group subject in
        # _receive_neonize_message, so we read it from the first contact.
        if str(token or "").endswith("@g.us"):
            contacts = update.get("contacts", [])
            if contacts:
                profile = contacts[0].get("profile") or {}
                name = (
                    profile.get("name")
                    or profile.get("pushname")
                    or profile.get("username")
                )
                if name:
                    return name
            return str(token)
        # If the contact in the update matches the channel token (wa_id ==
        # token) AND is not the message sender, use the contact's name for the
        # channel.  This is important for messages sent by the connected
        # account (IsFromMe): the channel must be named after the recipient,
        # not after ourselves.  For incoming messages the contact == sender, so
        # we fall through to the author (res.partner) check below.
        contact = self._whatsapp_get_contact(token, update)
        profile = contact.get("profile") or {}
        contact_name = (
            profile.get("name") or profile.get("pushname") or profile.get("username")
        )
        message_sender = str(
            (update.get("messages") or [{}])[0].get("from") or ""
        )
        name = contact_name or ""
        if (
            contact_name
            and str(contact.get("wa_id") or "") == str(token)
            and contact.get("wa_id") != message_sender
        ):
            return contact_name
        if author and author._name == "res.partner":
            return author.name
        if contact_name:
            return contact_name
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

    def _normalize_whatsapp_token(self, token):
        """Normalize a WhatsApp token to canonical digits-only format.

        WhatsApp Web sometimes reports JIDs with server suffix
        (e.g. ``5511930014859@c.us``), while the Meta API uses bare digits
        (e.g. ``5511930014859``). This method strips the server suffix and
        non-digit characters so both gateways can share the same channel
        token for the same phone number.
        """
        token = str(token or "").strip()
        if not token:
            return token
        # If it's a JID with server suffix, extract the user part (phone number)
        if "@" in token:
            user, _server = token.split("@", 1)
            token = user
        # Keep only digits
        phone = re.sub(r"\D", "", token)
        if phone:
            return phone
        return token

    def _normalize_whatsapp_token_cus(self, token):
        """Normalize a WhatsApp token to canonical @c.us JID format.

        Used when the neonize client requires the full JID (with @c.us).
        """
        token = self._normalize_whatsapp_token(token)
        if token and "@" not in token:
            return f"{token}@c.us"
        return token

    def _get_channel(self, gateway, token, update, force_create=False):
        """Find or create the discuss.channel for an incoming WhatsApp message.

        This method is shared-compatible: a channel created by the Meta API
        gateway (bare phone token) can be reused by the WhatsApp Web gateway
        (@c.us token) and vice-versa, so both gateways store messages in the
        same discuss.channel and users with different gateway configurations
        can see the same conversation history.

        The gateway_id of the channel is NOT switched: the channel keeps its
        original gateway so outgoing messages keep using the same gateway that
        created the conversation.  Incoming messages from any gateway are
        posted to the same shared channel.
        """
        # Normalize to digits-only for cross-gateway matching
        norm_token = self._normalize_whatsapp_token(token)
        cus_token = self._normalize_whatsapp_token_cus(token)

        Channel = gateway.env["discuss.channel"]

        # 1. Exact match: channel already linked to this gateway + token
        #    (try both normalized and @c.us forms)
        for candidate in (norm_token, cus_token):
            chat_id = gateway._get_channel_id(candidate)
            if chat_id:
                channel = gateway.env["discuss.channel"].browse(chat_id)
                self._ensure_unassigned_user_member(gateway, channel)
                return channel

        # 2. Fallback: any channel with the same token (possibly another
        #    gateway: Meta API or another WhatsApp Web instance).  Reuse the
        #    channel WITHOUT switching its gateway_id so both gateways share
        #    the same conversation history.
        other_channel = Channel.search(
            [
                "|",
                ("gateway_channel_token", "=", norm_token),
                ("gateway_channel_token", "=", cus_token),
            ],
            limit=1,
        )
        if other_channel:
            other_channel = other_channel[0]
            # Ensure the partner is linked to this gateway too (for author
            # resolution on future incoming messages).
            self._ensure_partner_gateway_link(gateway, other_channel, update)
            # Notify channel members that a new message arrived.
            other_channel._broadcast(
                other_channel.channel_member_ids.mapped("partner_id").ids
            )
            self._ensure_unassigned_user_member(gateway, other_channel)
            return other_channel

        # 3. No channel exists yet: create a new one linked to this gateway.
        if not force_create and gateway.has_new_channel_security:
            return False
        # Use @c.us format for the channel token so neonize can address it.
        channel_token = cus_token
        channel = gateway.env["discuss.channel"].create(
            self._get_channel_vals(gateway, channel_token, update)
        )
        channel._broadcast(channel.channel_member_ids.mapped("partner_id").ids)
        self._ensure_unassigned_user_member(gateway, channel)
        return channel

    def _is_registered_contact(self, gateway, author_id):
        """Return whether ``author_id`` is a registered res.partner for this gateway.

        A contact is considered registered when it is already linked to the
        gateway through ``res.partner.gateway.channel`` or when a
        ``res.partner`` matches its phone number.
        """
        if not author_id:
            return False
        author_id = str(author_id)
        if self.env["res.partner.gateway.channel"].sudo().search(
            [
                ("gateway_id", "=", gateway.id),
                ("gateway_token", "=", author_id),
            ],
            limit=1,
        ):
            return True
        return bool(self._whatsapp_find_partner(author_id))

    def _get_or_create_unassigned_channel(self, gateway):
        """Return the ``Não Atribuídos`` channel for this gateway, creating it
        if needed.

        [DEPRECATED] This method is kept for backward compatibility only.
        Messages from non-registered contacts now create individual channels
        per contact automatically, instead of being routed to a single
        "Não Atribuídos" channel.
        """
        gateway.ensure_one()
        if gateway.unassigned_channel_id and gateway.unassigned_channel_id.exists():
            return gateway.unassigned_channel_id
        Channel = self.env["discuss.channel"].sudo()
        channel = Channel.search(
            [
                ("gateway_id", "=", gateway.id),
                ("channel_type", "=", "gateway"),
                ("name", "=", "Não Atribuídos"),
            ],
            limit=1,
        )
        if not channel:
            members = []
            # Adicionar todos os usuários do gateway como membros
            for user in gateway.member_ids:
                if user.partner_id:
                    members.append(
                        Command.create({"partner_id": user.partner_id.id})
                    )
            # Garantir que o usuário atual também seja membro (para ver no Discuss)
            current_user = self.env.user
            if (
                current_user.partner_id
                and current_user.partner_id.id
                not in [m[2]["partner_id"] for m in members if m[2].get("partner_id")]
            ):
                members.append(
                    Command.create({"partner_id": current_user.partner_id.id})
                )
            channel = Channel.create(
                {
                    "name": "Não Atribuídos",
                    "channel_type": "gateway",
                    "gateway_id": gateway.id,
                    # Use @c.us suffix so _normalize_whatsapp_token keeps the
                    # token intact (otherwise non-digits would be stripped).
                    "gateway_channel_token": f"unassigned_{gateway.id}@c.us",
                    "description": self.env._(
                        "Mensagens recebidas de contatos não cadastrados "
                        "no WhatsApp Web."
                    ),
                    "channel_member_ids": members,
                }
            )
            gateway.write({"unassigned_channel_id": channel.id})
            _logger.info(
                "Canal 'Não Atribuídos' criado para gateway %s com %d membros",
                gateway.id,
                len(members),
            )
        elif not gateway.unassigned_channel_id:
            gateway.write({"unassigned_channel_id": channel.id})
        return channel

    @staticmethod
    def _read_group_name(group_info):
        """Extrair o nome do grupo de um objeto GroupInfo do neonize.

        O neonize 0.13+ expõe o nome do grupo no campo ``GroupName`` do
        :class:`GroupInfo`, que é um protobuf message com campo ``Name``.
        O ``GroupTopic`` também é um protobuf com campo ``Topic``.
        Alguns builds podem expor aliases, portanto tentamos vários
        nomes de atributo por compatibilidade.
        """
        if group_info is None:
            return None
        # Primeiro tenta GroupName (protobuf message com campo Name)
        gn = getattr(group_info, "GroupName", None)
        if gn:
            name = getattr(gn, "Name", None)
            if name:
                return str(name)
        # Tenta GroupTopic (protobuf message com campo Topic)
        gt = getattr(group_info, "GroupTopic", None)
        if gt:
            topic = getattr(gt, "Topic", None)
            if topic:
                return str(topic)
        # Fallbacks para compatibilidade com builds antigos
        for attr in ("group_name", "Subject", "subject", "name", "title"):
            value = getattr(group_info, attr, None)
            if value:
                # Se for protobuf message, tenta extrair Name/Topic
                if hasattr(value, "Name"):
                    return str(getattr(value, "Name", "") or "")
                if hasattr(value, "Topic"):
                    return str(getattr(value, "Topic", "") or "")
                return str(value)
        return None

    def _get_group_subject(self, client, chat_jid):
        """Try to fetch the WhatsApp group subject from the neonize client.

        Returns ``None`` when the subject cannot be determined, so the caller
        can fall back to the channel token.

        O neonize 0.12+ expõe o nome do grupo através de:
        - ``client.get_group_info(jid)`` → :class:`GroupInfo.GroupName`
        - ``client.get_joined_groups()`` → lista de :class:`GroupInfo` para
          todos os grupos do usuário logado
        """
        try:
            # chat_jid pode ser um token (ex: "1234567890@g.us") ou um objeto JID
            jid = chat_jid
            if isinstance(chat_jid, str):
                # Converter token para JID do neonize
                try:
                    from .whatsapp_web_manager import token_to_jid
                    jid = token_to_jid(chat_jid)
                    _logger.debug(
                        "Token %s convertido para JID: User=%s Server=%s",
                        chat_jid,
                        getattr(jid, "User", "?"),
                        getattr(jid, "Server", "?"),
                    )
                except Exception as exc:
                    _logger.warning(
                        "Não foi converter token %s para JID: %s", chat_jid, exc
                    )
                    jid = chat_jid

            jid_str = str(jid)
            user_only = getattr(jid, "User", None) or chat_jid.split("@")[0] if isinstance(chat_jid, str) else None

            # Método 1: get_group_info(jid) → GroupInfo.GroupName
            if hasattr(client, "get_group_info"):
                try:
                    info = client.get_group_info(jid)
                    subject = self._read_group_name(info)
                    if subject:
                        _logger.info(
                            "Group subject obtido via get_group_info para %s: %s",
                            chat_jid,
                            subject,
                        )
                        return subject
                    _logger.warning(
                        "get_group_info retornou vazio para %s (info=%s)",
                        chat_jid,
                        info,
                    )
                except Exception as exc:
                    _logger.warning(
                        "get_group_info falhou para %s: %s", chat_jid, exc
                    )

            # Método 2: get_joined_groups() → buscar o grupo na lista de grupos do usuário
            if hasattr(client, "get_joined_groups"):
                try:
                    joined = client.get_joined_groups() or []
                    for g in joined:
                        g_jid = getattr(g, "JID", None) or getattr(g, "jid", None)
                        g_name = self._read_group_name(g)
                        if g_jid and str(g_jid) == jid_str:
                            if g_name:
                                _logger.info(
                                    "Group subject obtido via get_joined_groups para %s: %s",
                                    chat_jid,
                                    g_name,
                                )
                                return g_name
                        # Também tentar comparar apenas o User (número) quando o JID
                        # completo não bater por causa do servidor (@g.us vs @c.us)
                        if g_jid and str(g_jid).endswith("@g.us") and user_only:
                            g_user = str(g_jid).split("@")[0]
                            if g_user == user_only:
                                g_name = self._read_group_name(g)
                                if g_name:
                                    _logger.info(
                                        "Group subject obtido via get_joined_groups (user match) para %s: %s",
                                        chat_jid,
                                        g_name,
                                    )
                                    return g_name
                except Exception as exc:
                    _logger.warning(
                        "get_joined_groups falhou para %s: %s", chat_jid, exc
                    )

            _logger.warning(
                "Não foi possível obter subject do grupo %s via neonize - retornando None",
                chat_jid,
            )
            return None
        except Exception as exc:
            _logger.warning(
                "Could not fetch WhatsApp group subject for %s: %s", chat_jid, exc
            )
            return None

    def _ensure_partner_gateway_link(self, gateway, channel, update):
        """Link the message author partner to this gateway if not already."""
        author = self._get_author(gateway, update)
        if not author or author._name != "res.partner":
            return
        PartnerGatewayChannel = gateway.env["res.partner.gateway.channel"].sudo()
        existing = PartnerGatewayChannel.search(
            [
                ("partner_id", "=", author.id),
                ("gateway_id", "=", gateway.id),
            ],
            limit=1,
        )
        if not existing:
            PartnerGatewayChannel.create(
                {
                    "name": gateway.name,
                    "partner_id": author.id,
                    "gateway_id": gateway.id,
                    "gateway_token": str(
                        self._whatsapp_get_sender(update.get("messages", [{}])[0])
                        if update.get("messages")
                        else channel.gateway_channel_token
                    ),
                }
            )

    def _receive_update(self, channel, update):
        """Process an incoming WhatsApp update dictionary.

        ``channel`` is the target ``discuss.channel`` where the messages must
        be posted.  When a message was sent by the connected account
        (``fromMe``), the recipient (``to``) is used instead of the sender
        (``from``) so the message lands in the contact's conversation channel
        instead of creating a separate channel for our own number.
        """
        if not update:
            return
        gateway = channel.gateway_id if channel else False
        if not gateway:
            _logger.warning(
                "Ignoring WhatsApp Web update without a target channel/gateway."
            )
            return
        for message in update.get("messages", []):
            # For messages sent by us (fromMe), route to the recipient (to)
            # instead of our own number (from), so messages are grouped in the
            # contact's conversation channel.
            is_from_me = bool(message.get("fromMe"))
            if is_from_me:
                token = message.get("to") or message.get("chat_token") or ""
                # Normalize to @c.us so our own messages land in the contact's
                # existing conversation channel instead of a separate one.
                token = self._normalize_whatsapp_token_cus(token)
            else:
                token = self._whatsapp_get_sender(message)
            if not token:
                _logger.warning(
                    "Ignoring WhatsApp Web message %s without recipient/sender",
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

    def _ensure_unassigned_user_member(self, gateway, channel):
        """Se o WhatsApp Central estiver configurado para atribuir mensagens
        não atribuídas diretamente a um usuário, garante que esse usuário seja
        membro do canal para enxergar a mensagem chegada.

        Lê os parâmetros ``whatsapp_central_settings.wa_unassigned_action`` e
        ``whatsapp_central_settings.wa_unassigned_user_id`` do
        ``ir.config_parameter``.
        """
        try:
            ICPSudo = self.env["ir.config_parameter"].sudo()
            action = ICPSudo.get_param(
                "whatsapp_central_settings.wa_unassigned_action"
            ) or "list"
            user_id = ICPSudo.get_param(
                "whatsapp_central_settings.wa_unassigned_user_id"
            )
            user_id = int(user_id) if user_id else False
        except Exception:
            return

        if action != "assign" or not user_id:
            return

        try:
            user = self.env["res.users"].sudo().browse(user_id)
            if not user.exists() or not user.partner_id:
                return
            already_member = channel.channel_member_ids.filtered(
                lambda m: m.partner_id.id == user.partner_id.id
            )
            if already_member:
                return
            channel.sudo().write(
                {
                    "channel_member_ids": [
                        (0, 0, {"partner_id": user.partner_id.id})
                    ]
                }
            )
            _logger.info(
                "Usuário %s adicionado como membro do canal %s (auto-atribuição WhatsApp Central)",
                user.login,
                channel.id,
            )
        except Exception:
            _logger.exception(
                "Falha ao adicionar usuário %s ao canal %s (auto-atribuição)",
                user_id,
                channel.id,
            )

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

        gateway_message_id = message.get("id") or False

        # Duplicate detection: check if this WhatsApp message was already
        # processed for this channel. The gateway_message_id is the external
        # WhatsApp message ID, which is unique per message.
        existing_notification = (
            self.env["mail.notification"]
            .sudo()
            .search(
                [
                    ("gateway_channel_id", "=", chat.id),
                    ("gateway_message_id", "=", gateway_message_id),
                ],
                limit=1,
            )
        )
        if existing_notification:
            _logger.debug(
                "Skipping duplicate WhatsApp Web message %s on channel %s",
                gateway_message_id,
                chat.id,
            )
            return

        # Não registrar mensagens sem conteúdo visível: apenas mensagens com
        # texto ou anexos são armazenadas. Mensagens de tipo text sem corpo,
        # notificações de sistema, dispositivos vinculados (@lid), etc. são
        # ignoradas para não poluir o chatter com mensagens vazias.
        if not body and not attachments:
            _logger.debug(
                "Ignoring WhatsApp Web message %s without visible content "
                "(type=%s) on channel %s",
                gateway_message_id,
                message.get("type") or "desconhecido",
                chat.id,
            )
            return

        author = self._get_author(chat.gateway_id, value)
        if author and author._name == "mail.guest":
            chat = chat.with_user(self.env.ref("base.public_user").id).with_context(
                guest=author
            )

        # Ensure the message author is a member of the channel so they can see
        # the message in Discuss. This is critical for IsFromMe messages: the
        # channel may already exist (created when the contact messaged us) with
        # only the contact as a member. We must add ourselves so our own sent
        # messages appear in the contact's conversation channel instead of a
        # separate one.
        if author and author.id:
            already_member = chat.channel_member_ids.filtered(
                lambda m: (
                    m.partner_id.id == author.id
                    if author._name == "res.partner"
                    else m.guest_id.id == author.id
                    if author._name == "mail.guest"
                    else False
                )
            )
            if not already_member:
                chat.sudo().write(
                    {
                        "channel_member_ids": [
                            (
                                0,
                                0,
                                {
                                    "partner_id": (
                                        author.id if author._name == "res.partner" else False
                                    ),
                                    "guest_id": (
                                        author.id if author._name == "mail.guest" else False
                                    ),
                                },
                            )
                        ]
                    }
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
        # Create a gateway notification for the incoming message so it can
        # be identified and counted as a received message (e.g. in the
        # Technical > Messages / mail.message menu).  The notification links
        # the message to its gateway channel and stores the external WhatsApp
        # message id.  send_gateway() must NOT be called: the message was
        # already received and must not be re-sent.
        self.env["mail.notification"].create(
            {
                "mail_message_id": new_message.id,
                "gateway_channel_id": chat.id,
                "notification_type": "gateway",
                "gateway_type": "whatsapp_web",
                "gateway_message_id": gateway_message_id,
            }
        )
        self._post_process_message(new_message, chat)

        # Replicate the incoming message to linked business records (chatter
        # copy), so users with different gateway configurations can see the
        # same conversation history on crm.lead, sale.order, etc.
        self._post_to_linked_threads(new_message, chat)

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

        # Regra: apenas o vendedor atribuído ao registro pode enviar mensagens
        # pelo WhatsApp Web, exceto gerentes de vendas e comissões de SDR.
        if channel and record.mail_message_id:
            linked_record = self.env[record.mail_message_id.model].sudo().browse(
                record.mail_message_id.res_id
            )
            if linked_record.exists() and "user_id" in linked_record._fields:
                if (
                    linked_record.user_id
                    and linked_record.user_id != self.env.user
                    and not self.env.user.has_group("sales_team.group_sale_manager")
                    and not self.env.user.has_group(
                        "crm_commissions.group_crm_commission_sdr"
                    )
                ):
                    failure_reason = (
                        "Only the assigned salesperson can send WhatsApp messages "
                        "for this record."
                    )
                    _logger.warning(
                        "Cannot send message id %s: %s", record.id, failure_reason
                    )
                    record.sudo().write(
                        {
                            "notification_status": "exception",
                            "failure_reason": failure_reason,
                            "failure_type": "unknown",
                        }
                    )
                    if raise_exception:
                        raise MailDeliveryException(
                            self.env._("Only the assigned salesperson can send WhatsApp messages for this record.")
                        )
                    return

        # Verificar o estado da sessão antes de enviar
        session_state = "unknown"
        session = manager.get_session(gateway.id)
        if session:
            with session.lock:
                session_state = session.state or "unknown"
        if session_state != "connected":
            failure_reason = (
                f"WhatsApp Web gateway não está conectado (estado={session_state}). "
                f"Leia novamente o QR code no formulário do gateway para conectar."
            )
            _logger.warning(
                "Cannot send message id %s: %s", record.id, failure_reason
            )
            record.sudo().write(
                {
                    "notification_status": "exception",
                    "failure_reason": failure_reason,
                    "failure_type": "unknown",
                }
            )
            if raise_exception:
                raise MailDeliveryException(
                    self.env._(
                        "O gateway WhatsApp Web não está conectado. "
                        "Leia novamente o QR code no formulário do gateway para conectar."
                    )
                )
            return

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
            # Atualizar o estado da sessão para o diagnóstico
            try:
                session = manager.get_session(gateway.id)
                if session:
                    with session.lock:
                        session_state = session.state or "unknown"
            except Exception:
                session_state = "unavailable"

            # Fornecer uma mensagem de erro mais clara quando o contato não for
            # reconhecido pelo cliente WhatsApp Web.
            exc_str = str(exc)
            if "unknown server" in exc_str or "unknown server c.us" in exc_str:
                user_message = (
                    "O cliente WhatsApp Web não reconhece este contato para envio. "
                    "Abra o WhatsApp Web no navegador ou no celular conectado e envie "
                    "uma mensagem para este contato primeiro. Depois tente novamente pelo Odoo."
                )
                failure_reason = f"{exc_str} [session_state={session_state}]"
            else:
                user_message = exc_str
                failure_reason = f"{exc_str} [session_state={session_state}]"

            if raise_exception:
                raise MailDeliveryException(
                    self.env._("Unable to send the WhatsApp Web message")
                ) from exc
            _logger.warning(
                "Issue sending message with id %s (session_state=%s): %s",
                record.id,
                session_state,
                exc,
            )
            record.sudo().write(
                {
                    "notification_status": "exception",
                    "failure_reason": failure_reason,
                    "failure_type": "unknown",
                }
            )
            # Notificar o usuário com a mensagem mais clara
            try:
                record.mail_message_id._notify_message_notification_update()
            except Exception:
                pass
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

    # ------------------------------------------------------------------
    # Chatter replication (business record copy)
    # ------------------------------------------------------------------

    def _post_to_linked_threads(self, message, channel):
        """Replicate a WhatsApp Web message to linked business records (chatter).

        Finds all ``mail.whatsapp.chatter.link`` records pointing to this
        channel and posts a copy of the message on each linked record
        (e.g. crm.lead, sale.order), so users with different gateway
        configurations can see the same conversation history on the business
        record chatter.
        """
        if MailWhatsappChatterLink is None:
            return
        links = (
            self.env["mail.whatsapp.chatter.link"]
            .sudo()
            .search([("channel_id", "=", channel.id)])
        )
        if not links:
            return
        author_id = (
            message.author_id.id if message.author_id and message.author_id._name == "res.partner" else False
        )
        for link in links:
            record = self.env[link.res_model].sudo().browse(link.res_id)
            if not record.exists():
                continue
            record.with_context(mail_gateway_sync_no_notify=True).message_post(
                body=message.body,
                author_id=author_id,
                gateway_type="whatsapp_web",
                message_type="comment",
                subtype_xmlid="mail.mt_comment",
                attachment_ids=message.attachment_ids.ids,
            )

    # ------------------------------------------------------------------
    # Additional neonize 0.14.0 operations
    # ------------------------------------------------------------------

    def mark_received_read(self, gateway, message_ids, chat_token, sender_token):
        """Mark received WhatsApp messages as read (send read receipts).

        Uses neonize's ``client.mark_read`` so the contact sees blue ticks
        for messages we have already displayed in the chatter.
        """
        manager = get_manager()
        try:
            manager.mark_read(
                gateway,
                message_ids=list(message_ids),
                chat_jid=chat_token,
                sender_jid=sender_token,
                receipt_type="read",
            )
            _logger.info(
                "Marked %d messages as read on WhatsApp for gateway %s",
                len(message_ids), gateway.id,
            )
        except Exception as exc:
            _logger.warning(
                "Failed to mark messages as read on WhatsApp: %s", exc
            )

    def send_typing_presence(self, gateway, token, state="composing", media="text"):
        """Send chat presence (typing / recording) to a WhatsApp contact."""
        manager = get_manager()
        try:
            manager.send_chat_presence(gateway, token, state, media)
        except Exception as exc:
            _logger.warning(
                "Failed to send chat presence to %s: %s", token, exc
            )

    def check_is_on_whatsapp(self, gateway, *numbers):
        """Check if the given phone numbers are registered on WhatsApp."""
        manager = get_manager()
        try:
            return manager.is_on_whatsapp(gateway, *numbers)
        except Exception as exc:
            _logger.warning(
                "Failed to check WhatsApp registration for %s: %s", numbers, exc
            )
            return []

    def send_album(self, gateway, channel, files, caption=None):
        """Send an album of images/videos to a WhatsApp contact.

        ``files`` is a list of raw media bytes.  Returns the manager response.
        """
        manager = get_manager()
        token = channel.gateway_channel_token
        try:
            return manager.send_album(gateway, token, files, caption=caption)
        except Exception as exc:
            _logger.warning(
                "Failed to send WhatsApp album to %s: %s", token, exc
            )
            return None

    def send_contact(self, gateway, channel, contact_name, contact_number):
        """Send a contact card to a WhatsApp contact."""
        manager = get_manager()
        token = channel.gateway_channel_token
        try:
            return manager.send_contact(
                gateway, token, contact_name, contact_number
            )
        except Exception as exc:
            _logger.warning(
                "Failed to send WhatsApp contact to %s: %s", token, exc
            )
            return None

    def get_profile_picture(self, gateway, channel):
        """Get the profile picture info for a WhatsApp contact."""
        manager = get_manager()
        token = channel.gateway_channel_token
        try:
            return manager.get_profile_picture(gateway, token)
        except Exception as exc:
            _logger.warning(
                "Failed to get WhatsApp profile picture for %s: %s", token, exc
            )
            return None

    def pin_message(self, gateway, channel, message_id, duration_seconds=0):
        """Pin a message in a chat."""
        manager = get_manager()
        token = channel.gateway_channel_token
        try:
            return manager.pin_message(gateway, token, message_id, duration_seconds)
        except Exception as exc:
            _logger.warning(
                "Failed to pin WhatsApp message %s: %s", message_id, exc
            )
            return None

    def archive_chat(self, gateway, channel, archive=True):
        """Archive or unarchive a chat."""
        manager = get_manager()
        token = channel.gateway_channel_token
        try:
            return manager.archive_chat(gateway, token, archive)
        except Exception as exc:
            _logger.warning(
                "Failed to archive/unarchive chat %s: %s", token, exc
            )
            return None

    def mute_chat(self, gateway, channel, mute=True, duration_seconds=None):
        """Mute or unmute a chat."""
        manager = get_manager()
        token = channel.gateway_channel_token
        try:
            return manager.mute_chat(gateway, token, mute, duration_seconds)
        except Exception as exc:
            _logger.warning(
                "Failed to mute/unmute chat %s: %s", token, exc
            )
            return None

    def block_contact(self, gateway, channel, block=True):
        """Block or unblock a contact."""
        manager = get_manager()
        token = channel.gateway_channel_token
        try:
            return manager.block_contact(gateway, token, block)
        except Exception as exc:
            _logger.warning(
                "Failed to block/unblock contact %s: %s", token, exc
            )
            return None

    def add_group_participants(self, gateway, group_channel, participant_tokens):
        """Add participants to a group."""
        manager = get_manager()
        group_token = group_channel.gateway_channel_token
        try:
            return manager.add_group_participants(gateway, group_token, participant_tokens)
        except Exception as exc:
            _logger.warning(
                "Failed to add group participants to %s: %s", group_token, exc
            )
            return None

    def remove_group_participants(self, gateway, group_channel, participant_tokens):
        """Remove participants from a group."""
        manager = get_manager()
        group_token = group_channel.gateway_channel_token
        try:
            return manager.remove_group_participants(gateway, group_token, participant_tokens)
        except Exception as exc:
            _logger.warning(
                "Failed to remove group participants from %s: %s", group_token, exc
            )
            return None

    def promote_group_participants(self, gateway, group_channel, participant_tokens):
        """Promote participants to admins in a group."""
        manager = get_manager()
        group_token = group_channel.gateway_channel_token
        try:
            return manager.promote_group_participants(gateway, group_token, participant_tokens)
        except Exception as exc:
            _logger.warning(
                "Failed to promote group participants in %s: %s", group_token, exc
            )
            return None

    def demote_group_participants(self, gateway, group_channel, participant_tokens):
        """Demote admins to regular participants in a group."""
        manager = get_manager()
        group_token = group_channel.gateway_channel_token
        try:
            return manager.demote_group_participants(gateway, group_token, participant_tokens)
        except Exception as exc:
            _logger.warning(
                "Failed to demote group participants in %s: %s", group_token, exc
            )
            return None

    def get_group_participants(self, gateway, group_token):
        """Get participants of a WhatsApp group via the manager."""
        manager = get_manager()
        try:
            return manager.get_group_participants(gateway, group_token)
        except Exception as exc:
            _logger.warning(
                "Failed to get group participants for %s: %s", group_token, exc
            )
            return []

    def _get_group_participants(self, gateway, group_token):
        """Alias for get_group_participants for wizard compatibility."""
        return self.get_group_participants(gateway, group_token)

    def set_group_subject(self, gateway, group_channel, subject):
        """Set the group subject/name."""
        manager = get_manager()
        group_token = group_channel.gateway_channel_token
        try:
            return manager.set_group_subject(gateway, group_token, subject)
        except Exception as exc:
            _logger.warning(
                "Failed to set group subject for %s: %s", group_token, exc
            )
            return None

    def set_disappearing_timer(self, gateway, channel, timer_seconds):
        """Set disappearing message timer for a chat."""
        manager = get_manager()
        token = channel.gateway_channel_token
        try:
            return manager.set_disappearing_timer(gateway, token, timer_seconds)
        except Exception as exc:
            _logger.warning(
                "Failed to set disappearing timer for %s: %s", token, exc
            )
            return None

    def get_business_profile(self, gateway, channel):
        """Get business profile info for a contact."""
        manager = get_manager()
        token = channel.gateway_channel_token
        try:
            return manager.get_business_profile(gateway, token)
        except Exception as exc:
            _logger.warning(
                "Failed to get business profile for %s: %s", token, exc
            )
            return None

    def get_privacy_settings(self, gateway):
        """Get privacy settings for the connected account."""
        manager = get_manager()
        try:
            return manager.get_privacy_settings(gateway)
        except Exception as exc:
            _logger.warning(
                "Failed to get privacy settings for gateway %s: %s", gateway.id, exc
            )
            return None

    def set_privacy_setting(self, gateway, setting_name, value):
        """Set a privacy setting."""
        manager = get_manager()
        try:
            return manager.set_privacy_setting(gateway, setting_name, value)
        except Exception as exc:
            _logger.warning(
                "Failed to set privacy setting %s for gateway %s: %s",
                setting_name, gateway.id, exc
            )
            return None

    def reject_call(self, gateway, call_id, from_channel):
        """Reject an incoming call."""
        manager = get_manager()
        from_token = from_channel.gateway_channel_token
        try:
            return manager.reject_call(gateway, call_id, from_token)
        except Exception as exc:
            _logger.warning(
                "Failed to reject call %s: %s", call_id, exc
            )
            return None

    def send_presence(self, gateway, presence):
        """Send presence update (available/unavailable)."""
        manager = get_manager()
        try:
            return manager.send_presence(gateway, presence)
        except Exception as exc:
            _logger.warning(
                "Failed to send presence %s: %s", presence, exc
            )
            return None

    def get_profile_picture_info(self, gateway, channel):
        """Get profile picture info with options."""
        manager = get_manager()
        token = channel.gateway_channel_token
        try:
            return manager.get_profile_picture_info(gateway, token)
        except Exception as exc:
            _logger.warning(
                "Failed to get profile picture info for %s: %s", token, exc
            )
            return None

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
                # Evitar criar vínculo duplicado: o constraint único
                # res_partner_gateway_channel_unique_partner_gateway impede
                # (partner_id, gateway_id) repetido. Se já existe um vínculo
                # para este partner+gateway, apenas atualiza o token se mudou.
                existing_link = (
                    self.env["res.partner.gateway.channel"]
                    .sudo()
                    .search(
                        [
                            ("partner_id", "=", partner.id),
                            ("gateway_id", "=", gateway.id),
                        ],
                        limit=1,
                    )
                )
                if existing_link:
                    if existing_link.gateway_token != str(author_id):
                        existing_link.write({"gateway_token": str(author_id)})
                else:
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
            # Em mensagens de grupo, o nome do contato no perfil é o subject
            # do grupo (usado para nomear o canal). O nome do autor não
            # cadastrado deve ser o push name (nome de exibição do WhatsApp),
            # portanto prioriza o pushname e usa o name apenas como fallback.
            contact_name = profile.get("pushname") or profile.get("name")
            if not contact_name:
                # Se o WhatsApp não enviou pushname/nome, tentar recuperar o
                # nome do parceiro cadastrado pelo telefone do autor.
                partner = self._whatsapp_find_partner(author_id)
                if partner and partner.name:
                    contact_name = partner.name
            return {
                "name": contact_name or "Anonymous",
                "gateway_id": gateway.id,
                "gateway_token": str(author_id),
            }
        # Sem contato no update: tentar buscar o nome pelo telefone do autor.
        partner = self._whatsapp_find_partner(author_id)
        if partner and partner.name:
            contact_name = partner.name
        else:
            contact_name = "Anonymous"
        return {
            "name": contact_name,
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

    def _run_manager_method(self, method, gateway, params=None):
        """Execute a manager operation via RPC and return the result."""
        if params is None:
            params = {}
        _logger.info("MailGatewayWhatsappWebService._run_manager_method: method=%s, gateway_id=%s", method, gateway.id if gateway else None)
        try:
            result = get_manager().run_manager_method(method, gateway, params)
            _logger.info("MailGatewayWhatsappWebService._run_manager_method: result=%s", result)
            return result
        except WhatsAppWebError as exc:
            _logger.warning("WhatsApp Web manager error (%s): %s", method, exc)
            raise
        except Exception as exc:
            _logger.exception("Failed to run WhatsApp Web manager method %s", method)
            raise


class DiscussChannel(models.Model):
    _inherit = "discuss.channel"

    whatsapp_group_subject = fields.Char(
        string="WhatsApp Group Subject",
        help="Subject do grupo do WhatsApp (apenas para canais de grupo @g.us)",
    )
    transfer_target_user_id = fields.Many2one(
        "res.users",
        string="Transfer Target User",
        help="Usuário para o qual a conversa está sendo transferida.",
    )
    transfer_state = fields.Selection(
        [
            ("pending", "Pendente"),
            ("approved", "Aprovado"),
            ("rejected", "Rejeitado"),
        ],
        string="Transfer State",
        default="pending",
        help="Estado da solicitação de transferência da conversa.",
    )
    transfer_requested_by = fields.Many2one(
        "res.users",
        string="Transfer Requested By",
        help="Usuário que solicitou a transferência.",
    )
    transfer_requested_date = fields.Datetime(
        string="Transfer Requested Date",
        help="Data da solicitação de transferência.",
    )
    transfer_message = fields.Text(
        string="Transfer Message",
        help="Mensagem/motivo da transferência.",
    )

    def action_fetch_group_subject(self):
        """Tentar obter o subject do grupo do WhatsApp via neonize.

        Disponível apenas para canais de grupo (@g.us). Tenta obter o nome
        real do grupo através do cliente neonize conectado.
        """
        self.ensure_one()
        if not self.gateway_channel_token or not self.gateway_channel_token.endswith("@g.us"):
            raise UserError(
                self.env._(
                    "Este canal não é um grupo do WhatsApp."
                )
            )
        Gateway = self.env["mail.gateway"].sudo()
        gateway = Gateway.sudo().browse(self.gateway_id.id)
        if not gateway.exists() or gateway.gateway_type != "whatsapp_web":
            raise UserError(
                self.env._(
                    "Este canal não está vinculado a um gateway WhatsApp Web."
                )
            )
        from odoo.addons.mail_gateway_whatsapp_web.models.whatsapp_web_manager import (
            get_manager,
        )
        manager = get_manager()
        try:
            subject = manager.get_group_subject(gateway, self.gateway_channel_token)
        except Exception as exc:
            _logger.exception(
                "Erro ao obter subject do grupo %s", self.gateway_channel_token
            )
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Erro"),
                    "type": "danger",
                    "message": str(exc),
                    "sticky": True,
                },
            }
        if subject:
            self.sudo().write({
                "whatsapp_group_subject": subject,
                "name": subject,
            })
            _logger.info(
                "Canal do grupo %s renomeado para '%s' via ação manual",
                self.id,
                subject,
            )
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Sucesso"),
                    "type": "success",
                    "message": self.env._(
                        "Nome do grupo atualizado para: %s", subject
                    ),
                    "sticky": False,
                },
            }
        else:
            _logger.warning(
                "Não foi possível obter subject do grupo %s via neonize",
                self.gateway_channel_token,
            )
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Não foi possível obter o nome do grupo"),
                    "type": "warning",
                    "message": self.env._(
                        "O cliente neonize não retornou o subject do grupo. "
                        "Verifique se o WhatsApp Web está conectado e tente novamente. "
                        "Você pode editar o nome manualmente no campo abaixo."
                    ),
                    "sticky": True,
                },
            }

    def action_switch_to_whatsapp_web(self):
        """Switch this gateway channel to the WhatsApp Web gateway.

        Used when a conversation was previously handled by another gateway and
        the user wants to continue it through WhatsApp Web. Updates the
        channel's gateway, its messages and gateway notifications.
        """
        self.ensure_one()
        if self.channel_type != "gateway":
            return False
        Gateway = self.env["mail.gateway"].sudo()
        whatsapp_web = Gateway.search(
            [("gateway_type", "=", "whatsapp_web")], limit=1
        )
        if not whatsapp_web:
            return False
        self.sudo().write({"gateway_id": whatsapp_web.id})
        # Update messages posted on this channel.
        messages = self.env["mail.message"].sudo().search(
            [("model", "=", "discuss.channel"), ("res_id", "=", self.id)]
        )
        if messages:
            messages.sudo().write({"gateway_type": "whatsapp_web"})
        # Update gateway notifications.
        notifications = self.env["mail.notification"].sudo().search(
            [("gateway_channel_id", "=", self.id)]
        )
        if notifications:
            notifications.sudo().write({"gateway_type": "whatsapp_web"})
        return True

    def action_claim(self):
        """Assume this conversation: add the current user as a channel member.

        Without this, a user who did not start the conversation cannot see it
        in Discuss (discuss.channel access rules limit access to channel
        members). Works for both WhatsApp Web and Meta API channels.
        """
        self.ensure_one()
        member = (
            self.env["discuss.channel.member"]
            .sudo()
            .search(
                [
                    ("channel_id", "=", self.id),
                    ("partner_id", "=", self.env.user.partner_id.id),
                ],
                limit=1,
            )
        )
        if not member:
            self.env["discuss.channel.member"].sudo().create(
                {
                    "channel_id": self.id,
                    "partner_id": self.env.user.partner_id.id,
                    "is_pinned": False,
                    "unpin_dt": False,
                }
            )
        return {
            "type": "ir.actions.client",
            "tag": "mail.action_discuss",
            "params": {"active_id": f"discuss.channel_{self.id}"},
        }

    def action_open_transfer_wizard(self):
        """Open the channel transfer wizard for WhatsApp Web."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "Transferir Conversa",
            "res_model": "discuss.channel.transfer.wizard.web",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_channel_id": self.id,
            },
        }


class MailMessage(models.Model):
    _inherit = "mail.message"

    def action_delete_gateway_message(self):
        """Delete a message received through a gateway (e.g. WhatsApp Web).

        Only messages linked to a gateway notification can be removed this way,
        to avoid accidentally deleting regular chatter messages. The gateway
        notification is unlinked first, then the message itself.
        """
        self.ensure_one()
        if not self.gateway_notification_ids:
            raise UserError(
                self.env._(
                    "Somente mensagens recebidas por um gateway podem ser apagadas."
                )
            )
        channel_id = (
            self.gateway_notification_ids[0].gateway_channel_id.id
            if self.gateway_notification_ids
            else False
        )
        self.gateway_notification_ids.sudo().unlink()
        self.sudo().unlink()
        _logger.info(
            "Deleted WhatsApp Web gateway message %s (gateway channel %s)",
            self.id,
            channel_id,
        )
        return True

    def _process_message_reaction(self, content, action, partner, guest=None):
        """Processar uma reação (adicionar/remover) nesta mensagem do WhatsApp Web.

        Delegada para ``mail.message._message_reaction`` do core discuss/mail,
        que cria ou remove o registro ``mail.message.reaction`` e notifica via
        bus os usuários online.

        :param str content: Conteúdo da reação (ex: emoji "👍")
        :param str action: "add" para adicionar, "remove" para remover
        :param res.partner partner: Parceiro que está reagindo
        :param mail.guest guest: Convidado que está reagindo (opcional)
        """
        self.ensure_one()
        from odoo.addons.mail.tools.discuss import Store

        store = Store()
        self.sudo()._message_reaction(content, action, partner, guest, store)
        return store.get_result()

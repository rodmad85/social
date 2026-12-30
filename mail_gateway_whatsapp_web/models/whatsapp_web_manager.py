# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""Direct WhatsApp Web integration powered by the neonize library.

The module keeps one :class:`neonize.client.NewClient` instance per gateway in
a background thread.  Sessions are persisted as SQLite files in the Odoo data
directory so the linked device survives Odoo restarts.

neonize embeds a Go runtime that does not survive ``fork()``.  Odoo's prefork
server imports addon modules in the master process before forking its HTTP
workers, therefore neonize is imported lazily, only inside the worker that
really runs the clients.  Since the sessions live in memory, a single worker
process owns the neonize clients at a time; the other workers forward their
requests to that owner through a loopback HTTP socket.
"""

import base64
import fcntl
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib import request as urlrequest

import odoo
from odoo import Command, SUPERUSER_ID, api, tools
from odoo.exceptions import UserError

NewClient = None
ConnectedEv = None
ConnectFailureEv = None
DisconnectedEv = None
LoggedOutEv = None
MessageEv = None
ReceiptEv = None
MessageDeleteForMeEv = None
ChatArchiveEv = None
ChatPinEv = None
ChatMuteEv = None
ChatMarkAsReadEv = None
ChatClearEv = None
ChatDeleteEv = None
JoinedGroupEv = None
GroupInfoEv = None
PushNameEv = None
CallOfferEv = None
CallAcceptEv = None
CallTerminateEv = None
CallRejectEv = None
BlocklistEv = None
BlocklistChangeEv = None
IdentityChangeEv = None
PictureEv = None
HistorySyncEv = None
build_jid = None
_NEONIZE_IMPORT_ERROR = None
_neonize_load_lock = threading.Lock()


def _load_neonize():
    """Import neonize lazily, inside the worker process (never in the master)."""
    global NewClient, ConnectedEv, ConnectFailureEv, DisconnectedEv
    global LoggedOutEv, MessageEv, ReceiptEv, MessageDeleteForMeEv
    global ChatArchiveEv, ChatPinEv, ChatMuteEv
    global ChatMarkAsReadEv, ChatClearEv, ChatDeleteEv
    global JoinedGroupEv, GroupInfoEv, PushNameEv
    global CallOfferEv, CallAcceptEv, CallTerminateEv, CallRejectEv
    global BlocklistEv, BlocklistChangeEv, IdentityChangeEv, PictureEv
    global HistorySyncEv
    global build_jid, _NEONIZE_IMPORT_ERROR

    if (
        NewClient is not None
        and ConnectedEv is not None
        and build_jid is not None
        and ReceiptEv is not None
        and MessageDeleteForMeEv is not None
        and ChatArchiveEv is not None
        and HistorySyncEv is not None
    ):
        return
    with _neonize_load_lock:
        if (
            NewClient is not None
            and ConnectedEv is not None
            and build_jid is not None
            and ReceiptEv is not None
            and MessageDeleteForMeEv is not None
            and ChatArchiveEv is not None
            and HistorySyncEv is not None
        ):
            return
        try:
            from neonize.client import NewClient as _NewClient
            from neonize.events import (
                ConnectedEv as _ConnectedEv,
                ConnectFailureEv as _ConnectFailureEv,
                DisconnectedEv as _DisconnectedEv,
                LoggedOutEv as _LoggedOutEv,
                MessageEv as _MessageEv,
                ReceiptEv as _ReceiptEv,
                MessageDeleteForMeEv as _MessageDeleteForMeEv,
                ChatArchiveEv as _ChatArchiveEv,
                ChatPinEv as _ChatPinEv,
                ChatMuteEv as _ChatMuteEv,
                ChatMarkAsReadEv as _ChatMarkAsReadEv,
                ChatClearEv as _ChatClearEv,
                ChatDeleteEv as _ChatDeleteEv,
                JoinedGroupEv as _JoinedGroupEv,
                GroupInfoEv as _GroupInfoEv,
                PushNameEv as _PushNameEv,
                CallOfferEv as _CallOfferEv,
                CallAcceptEv as _CallAcceptEv,
                CallTerminateEv as _CallTerminateEv,
                CallRejectEv as _CallRejectEv,
                BlocklistEv as _BlocklistEv,
                BlocklistChangeEv as _BlocklistChangeEv,
                IdentityChangeEv as _IdentityChangeEv,
                PictureEv as _PictureEv,
                HistorySyncEv as _HistorySyncEv,
            )
            from neonize.utils.jid import build_jid as _build_jid
        except ImportError as exc:
            _NEONIZE_IMPORT_ERROR = exc
            return
        # Keep attributes replaced by tests (e.g. NewClient).
        if NewClient is None:
            NewClient = _NewClient
        if ConnectedEv is None:
            ConnectedEv = _ConnectedEv
        if ConnectFailureEv is None:
            ConnectFailureEv = _ConnectFailureEv
        if DisconnectedEv is None:
            DisconnectedEv = _DisconnectedEv
        if LoggedOutEv is None:
            LoggedOutEv = _LoggedOutEv
        if MessageEv is None:
            MessageEv = _MessageEv
        if ReceiptEv is None:
            ReceiptEv = _ReceiptEv
        if MessageDeleteForMeEv is None:
            MessageDeleteForMeEv = _MessageDeleteForMeEv
        if ChatArchiveEv is None:
            ChatArchiveEv = _ChatArchiveEv
        if ChatPinEv is None:
            ChatPinEv = _ChatPinEv
        if ChatMuteEv is None:
            ChatMuteEv = _ChatMuteEv
        if ChatMarkAsReadEv is None:
            ChatMarkAsReadEv = _ChatMarkAsReadEv
        if ChatClearEv is None:
            ChatClearEv = _ChatClearEv
        if ChatDeleteEv is None:
            ChatDeleteEv = _ChatDeleteEv
        if JoinedGroupEv is None:
            JoinedGroupEv = _JoinedGroupEv
        if GroupInfoEv is None:
            GroupInfoEv = _GroupInfoEv
        if PushNameEv is None:
            PushNameEv = _PushNameEv
        if CallOfferEv is None:
            CallOfferEv = _CallOfferEv
        if CallAcceptEv is None:
            CallAcceptEv = _CallAcceptEv
        if CallTerminateEv is None:
            CallTerminateEv = _CallTerminateEv
        if CallRejectEv is None:
            CallRejectEv = _CallRejectEv
        if BlocklistEv is None:
            BlocklistEv = _BlocklistEv
        if BlocklistChangeEv is None:
            BlocklistChangeEv = _BlocklistChangeEv
        if IdentityChangeEv is None:
            IdentityChangeEv = _IdentityChangeEv
        if PictureEv is None:
            PictureEv = _PictureEv
        if HistorySyncEv is None:
            HistorySyncEv = _HistorySyncEv
        build_jid = _build_jid
        _NEONIZE_IMPORT_ERROR = None


_logger = logging.getLogger(__name__)

QR_TIMEOUT = 35
CONNECT_TIMEOUT = 15
RPC_TIMEOUT = 180
_MANAGER_LOCK_FILENAME = "manager.lock"
_MANAGER_INFO_FILENAME = "manager.json"


class WhatsAppWebError(Exception):
    """Raised when a WhatsApp Web operation cannot be completed."""


def _shared_sessions_dir():
    data_dir = tools.config.get("data_dir") or os.path.expanduser(
        "~/.local/share/Odoo"
    )
    path = os.path.join(data_dir, "whatsapp_web_sessions")
    os.makedirs(path, exist_ok=True)
    return path


def _response_id(response):
    if not response:
        return ""
    value = getattr(response, "ID", None) or getattr(response, "id", None)
    return str(value) if value else ""


def _run_manager_method(manager, method, gateway, gateway_id, params):
    """Execute a manager operation and return a JSON serialisable result."""
    if method == "stop_session":
        manager.stop_session(
            gateway_id,
            logout=bool(params.get("logout")),
            delete_session=bool(params.get("delete_session")),
        )
        return None
    if method == "fetch_qr_code":
        qr, error = manager.fetch_qr_code(
            gateway, refresh=bool(params.get("refresh"))
        )
        return [qr, error]
    if method == "connection_state":
        state, error = manager.connection_state(gateway)
        return [state, error]
    if method == "get_info":
        return manager.get_info(gateway)
    if method == "send_text":
        response = manager.send_text(
            gateway, params.get("token"), params.get("body")
        )
        return {"id": _response_id(response)}
    if method == "send_media":
        data = base64.b64decode(params.get("data") or "")
        response = manager.send_media(
            gateway,
            params.get("token"),
            data,
            params.get("media_type"),
            filename=params.get("filename"),
            mimetype=params.get("mimetype"),
            caption=params.get("caption"),
        )
        return {"id": _response_id(response)}
    if method == "get_group_subject":
        return manager.get_group_subject(
            gateway, params.get("channel_token")
        )
    if method == "list_groups":
        return manager.list_groups(gateway)
    if method == "get_group_participants":
        return manager.get_group_participants(
            gateway, params.get("group_token", "")
        )
    if method == "mark_read":
        manager.mark_read(
            gateway,
            params.get("message_ids", []),
            params.get("chat_jid", ""),
            params.get("sender_jid", ""),
            receipt_type=params.get("receipt_type", "read"),
            timestamp=params.get("timestamp"),
        )
        return None
    if method == "send_chat_presence":
        return manager.send_chat_presence(
            gateway,
            params.get("token", ""),
            params.get("state", "available"),
            params.get("media", "text"),
        )
    if method == "is_on_whatsapp":
        numbers = params.get("numbers", [])
        return manager.is_on_whatsapp(gateway, *numbers)
    if method == "send_album":
        data = [base64.b64decode(d or "") for d in params.get("files", [])]
        return manager.send_album(
            gateway,
            params.get("token", ""),
            data,
            caption=params.get("caption"),
        )
    if method == "send_contact":
        return manager.send_contact(
            gateway,
            params.get("token", ""),
            params.get("contact_name", ""),
            params.get("contact_number", ""),
        )
    if method == "get_profile_picture":
        return manager.get_profile_picture(
            gateway, params.get("token", "")
        )
    if method == "pin_message":
        return manager.pin_message(
            gateway,
            params.get("token", ""),
            params.get("message_id", ""),
            params.get("duration_seconds", 0),
        )
    if method == "archive_chat":
        return manager.archive_chat(
            gateway,
            params.get("token", ""),
            params.get("archive", True),
        )
    if method == "mute_chat":
        return manager.mute_chat(
            gateway,
            params.get("token", ""),
            params.get("mute", True),
            params.get("duration_seconds"),
        )
    if method == "block_contact":
        return manager.block_contact(
            gateway,
            params.get("token", ""),
            params.get("block", True),
        )
    if method == "add_group_participants":
        return manager.add_group_participants(
            gateway,
            params.get("group_token", ""),
            params.get("participant_tokens", []),
        )
    if method == "remove_group_participants":
        return manager.remove_group_participants(
            gateway,
            params.get("group_token", ""),
            params.get("participant_tokens", []),
        )
    if method == "promote_group_participants":
        return manager.promote_group_participants(
            gateway,
            params.get("group_token", ""),
            params.get("participant_tokens", []),
        )
    if method == "demote_group_participants":
        return manager.demote_group_participants(
            gateway,
            params.get("group_token", ""),
            params.get("participant_tokens", []),
        )
    if method == "set_group_subject":
        return manager.set_group_subject(
            gateway,
            params.get("group_token", ""),
            params.get("subject", ""),
        )
    if method == "set_disappearing_timer":
        return manager.set_disappearing_timer(
            gateway,
            params.get("token", ""),
            params.get("timer_seconds", 0),
        )
    if method == "get_business_profile":
        return manager.get_business_profile(
            gateway, params.get("token", "")
        )
    if method == "get_privacy_settings":
        return manager.get_privacy_settings(gateway)
    if method == "set_privacy_setting":
        return manager.set_privacy_setting(
            gateway,
            params.get("setting_name", ""),
            params.get("value", ""),
        )
    if method == "fetch_chat_history":
        return manager.fetch_chat_history(
            gateway,
            params.get("channel_token", ""),
            int(params.get("limit", 100)),
            params.get("before_id"),
        )
    if method == "reject_call":
        return manager.reject_call(
            gateway,
            params.get("call_id", ""),
            params.get("from_token", ""),
        )
    if method == "send_presence":
        return manager.send_presence(
            gateway, params.get("presence", "available")
        )
    if method == "get_profile_picture_info":
        return manager.get_profile_picture_info(
            gateway, params.get("token", "")
        )
    if method == "perform_initial_sync":
        limit = int(params.get("limit_per_chat", 50))
        return manager.perform_initial_sync(gateway, limit_per_chat=limit)
    raise WhatsAppWebError(f"Unknown WhatsApp Web operation: {method}")


def jid_to_token(jid):
    """Convert a neonize JID into the token format used by Odoo channels.

    Converts @s.whatsapp.net to @c.us for consistency.
    For @lid (Linked Device ID) the user part is kept so the message can
    still be routed to a channel.  The @lid server suffix is preserved so
    the token remains unique per linked device, and downstream
    ``_normalize_whatsapp_token`` will strip the server suffix when needed.
    """
    if jid is None:
        return ""
    user = getattr(jid, "User", "") or ""
    server = getattr(jid, "Server", "") or ""
    if server in ("s.whatsapp.net", "c.us"):
        server = "c.us"
    if user and server:
        return f"{user}@{server}"
    return user or server


def token_to_jid(token):
    """Convert an Odoo channel token into a neonize JID."""
    if build_jid is None:
        _load_neonize()
    if build_jid is None:
        raise WhatsAppWebError(
            "The 'neonize' Python package is required for WhatsApp Web."
        )
    token = str(token or "").strip()
    if not token:
        raise WhatsAppWebError("The recipient phone number is empty.")
    if "@" in token:
        user, server = token.split("@", 1)
        user = user.split(":")[0]
        # Converter s.whatsapp.net para c.us (contatos), manter @g.us (grupos)
        if server == "s.whatsapp.net":
            server = "c.us"
        # @c.us e @g.us são mantidos como estão
        return build_jid(user, server)
    phone = re.sub(r"\D", "", token)
    if not phone:
        raise WhatsAppWebError(f"Invalid WhatsApp recipient: {token}")
    return build_jid(phone, "s.whatsapp.net")


class _WhatsAppWebSession:
    """Runtime state of a single WhatsApp Web client."""

    def __init__(self, gateway_id, dbname, session_path, new_device):
        self.gateway_id = gateway_id
        self.dbname = dbname
        self.session_path = session_path
        self.new_device = new_device
        self.client = None
        self.thread = None
        self.state = "disconnected"
        self.qr = None
        self.qr_version = 0
        self.qr_updated_at = 0.0
        self.phone_number = None
        self.jid = None
        self.error = None
        self.stop_requested = False
        self.finished = threading.Event()
        self.lock = threading.RLock()

    def is_alive(self):
        return bool(self.thread and self.thread.is_alive())


class WhatsAppWebManager:
    """Manage neonize clients and sessions for all WhatsApp Web gateways."""

    def __init__(self):
        self._sessions = {}
        self._lock = threading.RLock()
        # Histórico assíncrono (neonize 0.14+): request_history_sync() é
        # assíncrono e as mensagens chegam via HistorySyncEv. Usamos esses
        # dicionários para que fetch_chat_history() possa aguardar as mensagens
        # do evento antes de retornar.
        self._history_lock = threading.Lock()
        self._history_messages = {}   # jid_token -> list[dict] de mensagens
        self._history_events = {}     # jid_token -> threading.Event

    @staticmethod
    def _require_neonize():
        _load_neonize()
        if NewClient is None:
            raise WhatsAppWebError(
                "The 'neonize' Python package is required for WhatsApp Web. "
                f"Details: {_NEONIZE_IMPORT_ERROR}"
            )

    def _sessions_dir(self):
        return _shared_sessions_dir()

    def session_path(self, gateway_id):
        return os.path.join(self._sessions_dir(), f"gateway_{gateway_id}")

    @staticmethod
    def _delete_session_files(path):
        for suffix in ("", "-wal", "-shm", "-journal"):
            try:
                os.remove(path + suffix)
            except FileNotFoundError:
                continue
            except OSError as exc:
                _logger.warning(
                    "Could not remove WhatsApp session file %s: %s", path, exc
                )

    def get_session(self, gateway_id):
        with self._lock:
            return self._sessions.get(gateway_id)

    def get_client(self, gateway_id):
        session = self.get_session(gateway_id)
        return session.client if session else None

    def _connect_thread(self, session):
        try:
            _logger.info(
                "Connect thread started for gateway %s, client=%s",
                session.gateway_id,
                session.client,
            )
            if session.client is None:
                raise WhatsAppWebError(
                    "WhatsApp Web client was not created (neonize may not be installed)."
                )
            session.client.connect()
            if not session.stop_requested and session.state in ("connecting", "qr"):
                session.state = "disconnected"
        except Exception as exc:
            if not session.stop_requested:
                _logger.exception(
                    "WhatsApp Web connection failed for gateway %s",
                    session.gateway_id,
                )
                session.error = str(exc)
                session.state = "unreachable"
            else:
                session.state = "disconnected"
        finally:
            session.finished.set()

    def _build_client(self, session):
        _logger.info(
            "Building WhatsApp client for gateway %s, NewClient=%s, path=%s",
            session.gateway_id,
            NewClient,
            session.session_path,
        )
        # neonize 0.14.0: NewClient(name, jid=None, props=None, uuid=None, new_device=False)
        # Use the session path as the name and the gateway id as uuid for uniqueness.
        client = NewClient(
            session.session_path,
            uuid=str(session.gateway_id),
            new_device=session.new_device,
        )
        _logger.info(
            "WhatsApp client built for gateway %s, client=%s",
            session.gateway_id,
            client,
        )

        def on_qr(_client, data):
            qr = (
                data.decode("utf-8", "replace")
                if isinstance(data, bytes)
                else str(data)
            )
            with session.lock:
                session.qr = qr
                session.qr_version += 1
                session.qr_updated_at = time.time()
                session.state = "qr"
                session.error = None

        def on_connected(cli, _event):
            _logger.info("WhatsApp Web connected for gateway %s", session.gateway_id)
            phone, jid = self._read_client_identity(cli)
            marker = json.dumps({"connected": True, "jid": jid, "phoneNumber": phone})
            self._persist_gateway(
                session,
                whatsapp_web_phone_number=phone or False,
                whatsapp_web_session_data=marker,
            )
            with session.lock:
                session.state = "connected"
                session.qr = None
                session.error = None
                session.phone_number = phone
                session.jid = jid
                # neonize 0.14.0 sets client.me on the Connected event (Device protobuf)
                session.client.me = cli.me

            # Verificar se precisa fazer sincronização inicial
            # Fazer em background thread para não bloquear a conexão
            def run_initial_sync():
                try:
                    registry = odoo.modules.registry.Registry(session.dbname)
                    with registry.cursor() as cr:
                        env = api.Environment(cr, SUPERUSER_ID, {})
                        gateway = env["mail.gateway"].sudo().browse(session.gateway_id)
                        if gateway.exists() and gateway.gateway_type == "whatsapp_web":
                            # Verificar se já fez sync inicial
                            if not gateway.whatsapp_web_initial_sync_done:
                                _logger.info(
                                    "Iniciando sincronização inicial (contatos + histórico) "
                                    "para gateway %s em background",
                                    session.gateway_id,
                                )
                                self.perform_initial_sync(gateway, limit_per_chat=50)
                            else:
                                _logger.info(
                                    "Sincronização inicial já realizada para gateway %s, pulando",
                                    session.gateway_id,
                                )
                except Exception as exc:
                    _logger.exception(
                        "Erro na sincronização inicial para gateway %s: %s",
                        session.gateway_id,
                        exc,
                    )

            threading.Thread(
                target=run_initial_sync,
                name=f"whatsapp-web-initial-sync-{session.gateway_id}",
                daemon=True,
            ).start()

        def on_disconnected(_cli, _event):
            with session.lock:
                if session.state != "unauthenticated" and not session.stop_requested:
                    _logger.warning(
                        "WhatsApp Web disconnected for gateway %s",
                        session.gateway_id,
                    )
                    session.state = "disconnected"
                    session.qr = None
                    # Try to reconnect automatically if we have a persisted session.
                    if (
                        session.dbname
                        and os.path.exists(session.session_path)
                    ):
                        _logger.info(
                            "Auto-reconnecting WhatsApp Web session for gateway %s",
                            session.gateway_id,
                        )
                        threading.Thread(
                            target=self._reconnect_session,
                            args=(session,),
                            name=f"whatsapp-web-reconnect-{session.gateway_id}",
                            daemon=True,
                        ).start()
                else:
                    session.qr = None

        def on_logged_out(_cli, _event):
            _logger.info("WhatsApp Web logged out for gateway %s", session.gateway_id)
            self._persist_gateway(
                session,
                whatsapp_web_phone_number=False,
                whatsapp_web_session_data=False,
                whatsapp_web_initial_sync_done=False,
            )
            with session.lock:
                session.state = "unauthenticated"
                session.qr = None
                session.phone_number = None
                session.jid = None

        def on_connect_failure(_cli, event):
            reason = str(getattr(event, "Reason", "") or "").strip()
            detail = str(getattr(event, "Message", "") or "").strip()
            error = " ".join(part for part in (reason, detail) if part)
            error = error or "Connection to WhatsApp servers failed."
            _logger.error(
                "WhatsApp Web connection failure for gateway %s: %s",
                session.gateway_id,
                error,
            )
            with session.lock:
                session.state = "unreachable"
                session.error = error
                session.qr = None

        def on_message(cli, event):
            try:
                # Removido o filtro IsFromMe para que mensagens da conta conectada
                # sejam processadas. A detecção de duplicatas é feita em
                # _receive_neonize_message e _process_update usando gateway_message_id.
                self._dispatch_incoming(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process incoming WhatsApp message for gateway %s",
                    session.gateway_id,
                )

        def on_history_sync(cli, event):
            """Process HistorySync events from neonize 0.14/0.15.

            The ``request_history_sync()`` call is asynchronous: the phone answers
            with older messages via this event instead of returning them directly.
            We parse the messages and post them to Odoo via _receive_update.
            """
            try:
                self._dispatch_history_sync(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process WhatsApp history sync for gateway %s",
                    session.gateway_id,
                )

        def on_receipt(cli, event):
            """Process delivery/read receipts from neonize 0.14.0.

            Maps the receipt to the corresponding mail.notification so the
            chatter can show delivered/read status for outgoing messages.
            """
            try:
                self._dispatch_receipt(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process WhatsApp receipt for gateway %s",
                    session.gateway_id,
                )

        def on_message_delete_for_me(cli, event):
            """Process messages deleted for me (the connected account).

            When the connected WhatsApp account deletes a received message,
            we can mark the corresponding Odoo message as deleted/archived.
            """
            try:
                self._dispatch_message_delete_for_me(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process message delete for gateway %s",
                    session.gateway_id,
                )

        def on_chat_archive(cli, event):
            """Process chat archive/unarchive events."""
            try:
                self._dispatch_chat_archive(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process chat archive for gateway %s",
                    session.gateway_id,
                )

        def on_chat_pin(cli, event):
            """Process chat pin/unpin events."""
            try:
                self._dispatch_chat_pin(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process chat pin for gateway %s",
                    session.gateway_id,
                )

        def on_chat_mute(cli, event):
            """Process chat mute/unmute events."""
            try:
                self._dispatch_chat_mute(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process chat mute for gateway %s",
                    session.gateway_id,
                )

        def on_chat_mark_as_read(cli, event):
            """Process chat mark as read events."""
            try:
                self._dispatch_chat_mark_as_read(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process chat mark as read for gateway %s",
                    session.gateway_id,
                )

        def on_chat_clear(cli, event):
            """Process chat clear events."""
            try:
                self._dispatch_chat_clear(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process chat clear for gateway %s",
                    session.gateway_id,
                )

        def on_chat_delete(cli, event):
            """Process chat delete events."""
            try:
                self._dispatch_chat_delete(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process chat delete for gateway %s",
                    session.gateway_id,
                )

        def on_joined_group(cli, event):
            """Process joined group events."""
            try:
                self._dispatch_joined_group(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process joined group for gateway %s",
                    session.gateway_id,
                )

        def on_group_info(cli, event):
            """Process group info update events."""
            try:
                self._dispatch_group_info(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process group info for gateway %s",
                    session.gateway_id,
                )

        def on_push_name(cli, event):
            """Process push name (profile name) change events."""
            try:
                self._dispatch_push_name(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process push name for gateway %s",
                    session.gateway_id,
                )

        def on_call_offer(cli, event):
            """Process incoming call offer events."""
            try:
                self._dispatch_call_offer(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process call offer for gateway %s",
                    session.gateway_id,
                )

        def on_call_accept(cli, event):
            """Process call accepted events."""
            try:
                self._dispatch_call_accept(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process call accept for gateway %s",
                    session.gateway_id,
                )

        def on_call_terminate(cli, event):
            """Process call terminated events."""
            try:
                self._dispatch_call_terminate(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process call terminate for gateway %s",
                    session.gateway_id,
                )

        def on_call_reject(cli, event):
            """Process call rejected events."""
            try:
                self._dispatch_call_reject(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process call reject for gateway %s",
                    session.gateway_id,
                )

        def on_blocklist(cli, event):
            """Process blocklist events."""
            try:
                self._dispatch_blocklist(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process blocklist for gateway %s",
                    session.gateway_id,
                )

        def on_blocklist_change(cli, event):
            """Process blocklist change events."""
            try:
                self._dispatch_blocklist_change(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process blocklist change for gateway %s",
                    session.gateway_id,
                )

        def on_identity_change(cli, event):
            """Process identity change events (key rotation)."""
            try:
                self._dispatch_identity_change(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process identity change for gateway %s",
                    session.gateway_id,
                )

        def on_picture(cli, event):
            """Process profile picture change events."""
            try:
                self._dispatch_picture(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process picture change for gateway %s",
                    session.gateway_id,
                )

        client.event.qr(on_qr)
        client.event(ConnectedEv)(on_connected)
        if ConnectFailureEv is not None:
            client.event(ConnectFailureEv)(on_connect_failure)
        client.event(DisconnectedEv)(on_disconnected)
        client.event(LoggedOutEv)(on_logged_out)
        client.event(MessageEv)(on_message)
        if HistorySyncEv is not None:
            client.event(HistorySyncEv)(on_history_sync)
        if ReceiptEv is not None:
            client.event(ReceiptEv)(on_receipt)
        if MessageDeleteForMeEv is not None:
            client.event(MessageDeleteForMeEv)(on_message_delete_for_me)
        if ChatArchiveEv is not None:
            client.event(ChatArchiveEv)(on_chat_archive)
        if ChatPinEv is not None:
            client.event(ChatPinEv)(on_chat_pin)
        if ChatMuteEv is not None:
            client.event(ChatMuteEv)(on_chat_mute)
        if ChatMarkAsReadEv is not None:
            client.event(ChatMarkAsReadEv)(on_chat_mark_as_read)
        if ChatClearEv is not None:
            client.event(ChatClearEv)(on_chat_clear)
        if ChatDeleteEv is not None:
            client.event(ChatDeleteEv)(on_chat_delete)
        if JoinedGroupEv is not None:
            client.event(JoinedGroupEv)(on_joined_group)
        if GroupInfoEv is not None:
            client.event(GroupInfoEv)(on_group_info)
        if PushNameEv is not None:
            client.event(PushNameEv)(on_push_name)
        if CallOfferEv is not None:
            client.event(CallOfferEv)(on_call_offer)
        if CallAcceptEv is not None:
            client.event(CallAcceptEv)(on_call_accept)
        if CallTerminateEv is not None:
            client.event(CallTerminateEv)(on_call_terminate)
        if CallRejectEv is not None:
            client.event(CallRejectEv)(on_call_reject)
        if BlocklistEv is not None:
            client.event(BlocklistEv)(on_blocklist)
        if BlocklistChangeEv is not None:
            client.event(BlocklistChangeEv)(on_blocklist_change)
        if IdentityChangeEv is not None:
            client.event(IdentityChangeEv)(on_identity_change)
        if PictureEv is not None:
            client.event(PictureEv)(on_picture)
        return client

    def _reconnect_session(self, session):
        """Attempt to reconnect a disconnected session in the background."""
        try:
            with session.lock:
                session.stop_requested = False
            # Wait briefly before reconnecting to avoid racing with WhatsApp.
            time.sleep(2)
            registry = odoo.modules.registry.Registry(session.dbname)
            with registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                gateway = env["mail.gateway"].sudo().browse(session.gateway_id)
                if gateway.exists():
                    self.ensure_session(gateway, fresh=False)
        except Exception:
            _logger.exception(
                "Auto-reconnect failed for gateway %s", session.gateway_id
            )

    def _dispatch_receipt(self, session, cli, event):
        """Process a neonize Receipt event and update the matching notification.

        neonize 0.14.0 emits Receipt events with MessageSource (chat, sender),
        ID (the message id) and a Type field indicating the receipt kind
        (delivery, read, played, etc.).  We look up the mail.notification by
        gateway_message_id and update its notification_status so the chatter
        reflects the delivery/read state.
        """
        registry = odoo.modules.registry.Registry(session.dbname)
        with registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            gateway = env["mail.gateway"].sudo().browse(session.gateway_id)
            if not gateway.exists() or gateway.gateway_type != "whatsapp_web":
                return

            source = getattr(event, "Info", None)
            if source is None:
                return
            msg_id = getattr(source, "ID", "") or ""
            chat_jid = getattr(source.MessageSource, "Chat", None) if hasattr(source, "MessageSource") else None
            receipt_type = getattr(source, "ReceiptType", None) or getattr(source, "Type", None)

            # Map neonize receipt types to Odoo notification statuses.
            status_map = {
                "delivery": "sent",
                "read": "read",
                "played": "read",
                "read_self": "read",
                "delivery_self": "sent",
            }
            new_status = status_map.get(str(receipt_type).lower()) if receipt_type else "sent"

            if not msg_id:
                return

            notification = (
                env["mail.notification"]
                .sudo()
                .search(
                    [
                        ("gateway_message_id", "=", msg_id),
                        ("gateway_channel_id.gateway_id", "=", gateway.id),
                    ],
                    limit=1,
                )
            )
            if not notification:
                return

            notification.sudo().write({"notification_status": new_status})
            if notification.mail_message_id:
                notification.mail_message_id._notify_message_notification_update()
            cr.commit()

    def _dispatch_message_delete_for_me(self, session, cli, event):
        """Process a neonize MessageDeleteForMe event.

        When the connected WhatsApp account deletes a message for itself,
        we can optionally mark the corresponding Odoo message.  For now we
        only log the event; the message remains visible in the chatter unless
        the user explicitly deletes it there too.
        """
        registry = odoo.modules.registry.Registry(session.dbname)
        with registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            gateway = env["mail.gateway"].sudo().browse(session.gateway_id)
            if not gateway.exists():
                return

            source = getattr(event, "Info", None)
            msg_id = getattr(source, "ID", "") if source else ""
            _logger.info(
                "MessageDeleteForMe received for gateway %s, message %s",
                session.gateway_id,
                msg_id,
            )
            cr.commit()

    # ------------------------------------------------------------------
    # Event dispatch methods for neonize 0.14.0+
    # ------------------------------------------------------------------

    def _get_author_from_jid(self, env, gateway, sender_jid):
        """Resolve a sender JID to an author (res.partner or mail.guest)."""
        if not sender_jid:
            return False
        from .whatsapp_web_manager import jid_to_token
        token = jid_to_token(sender_jid)
        if not token:
            return False
        # Try to find linked partner
        partner_channel = env["res.partner.gateway.channel"].sudo().search(
            [
                ("gateway_id", "=", gateway.id),
                ("gateway_token", "=", token),
            ],
            limit=1,
        )
        if partner_channel:
            return partner_channel.partner_id
        # Try to find by phone
        phone = token.split("@")[0]
        partner = env["res.partner"].sudo().search(
            [("phone_sanitized", "=", "+" + phone)], limit=1
        )
        if partner:
            return partner
        # Create guest
        guest = env["mail.guest"].sudo().search(
            [
                ("gateway_id", "=", gateway.id),
                ("gateway_token", "=", token),
            ],
            limit=1,
        )
        if not guest:
            guest = env["mail.guest"].sudo().create(
                {
                    "name": f"WhatsApp User {phone}",
                    "gateway_id": gateway.id,
                    "gateway_token": token,
                }
            )
        return guest

    def _dispatch_chat_archive(self, session, cli, event):
        """Process chat archive/unarchive event."""
        _logger.info("ChatArchive event for gateway %s", session.gateway_id)

    def _dispatch_chat_pin(self, session, cli, event):
        """Process chat pin/unpin event."""
        _logger.info("ChatPin event for gateway %s", session.gateway_id)

    def _dispatch_chat_mute(self, session, cli, event):
        """Process chat mute/unmute event."""
        _logger.info("ChatMute event for gateway %s", session.gateway_id)

    def _dispatch_chat_mark_as_read(self, session, cli, event):
        """Process chat mark as read event."""
        _logger.info("ChatMarkAsRead event for gateway %s", session.gateway_id)

    def _dispatch_chat_clear(self, session, cli, event):
        """Process chat clear event."""
        _logger.info("ChatClear event for gateway %s", session.gateway_id)

    def _dispatch_chat_delete(self, session, cli, event):
        """Process chat delete event."""
        _logger.info("ChatDelete event for gateway %s", session.gateway_id)

    def _dispatch_joined_group(self, session, cli, event):
        """Process joined group event - auto-create channel for the group."""
        info = getattr(event, "Info", None)
        if not info:
            return
        chat_jid = getattr(info.MessageSource, "Chat", None) if hasattr(info, "MessageSource") else None
        if chat_jid:
            from .whatsapp_web_manager import jid_to_token
            token = jid_to_token(chat_jid)
            _logger.info("Joined group %s for gateway %s", token, session.gateway_id)
            # Trigger channel creation via _get_or_create_unassigned_channel or similar
            registry = odoo.modules.registry.Registry(session.dbname)
            with registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                gateway = env["mail.gateway"].sudo().browse(session.gateway_id)
                if gateway.exists():
                    env["mail.gateway.whatsapp_web"]._get_channel(
                        gateway, token, {}, force_create=True
                    )
                    cr.commit()

    def _dispatch_group_info(self, session, cli, event):
        """Process group info update event (name, description, etc.)."""
        info = getattr(event, "Info", None)
        if not info:
            return
        chat_jid = getattr(info.MessageSource, "Chat", None) if hasattr(info, "MessageSource") else None
        if chat_jid:
            from .whatsapp_web_manager import jid_to_token
            token = jid_to_token(chat_jid)
            group_name = self._read_group_name(info)
            if group_name:
                _logger.info("Group %s updated name to: %s", token, group_name)
                # Update channel name if exists
                registry = odoo.modules.registry.Registry(session.dbname)
                with registry.cursor() as cr:
                    env = api.Environment(cr, SUPERUSER_ID, {})
                    channel = env["discuss.channel"].sudo().search(
                        [
                            ("gateway_channel_token", "=", token),
                            ("gateway_id.gateway_type", "=", "whatsapp_web"),
                        ],
                        limit=1,
                    )
                    if channel:
                        channel.sudo().write({"name": group_name})
                        cr.commit()

    def _dispatch_push_name(self, session, cli, event):
        """Process push name (profile name) change event."""
        _logger.info("PushName event for gateway %s", session.gateway_id)

    def _dispatch_call_offer(self, session, cli, event):
        """Process incoming call offer - log as missed/received call in chatter."""
        info = getattr(event, "Info", None)
        if not info:
            return
        caller_jid = getattr(info.MessageSource, "Sender", None) if hasattr(info, "MessageSource") else None
        call_id = getattr(info, "ID", "") or ""
        _logger.info("Incoming call %s from %s for gateway %s", call_id, caller_jid, session.gateway_id)

    def _dispatch_call_accept(self, session, cli, event):
        """Process call accepted event."""
        _logger.info("CallAccept event for gateway %s", session.gateway_id)

    def _dispatch_call_terminate(self, session, cli, event):
        """Process call terminated event."""
        _logger.info("CallTerminate event for gateway %s", session.gateway_id)

    def _dispatch_call_reject(self, session, cli, event):
        """Process call rejected event."""
        _logger.info("CallReject event for gateway %s", session.gateway_id)

    def _dispatch_blocklist(self, session, cli, event):
        """Process blocklist event."""
        _logger.info("Blocklist event for gateway %s", session.gateway_id)

    def _dispatch_blocklist_change(self, session, cli, event):
        """Process blocklist change event."""
        _logger.info("BlocklistChange event for gateway %s", session.gateway_id)

    def _dispatch_identity_change(self, session, cli, event):
        """Process identity change (key rotation) event."""
        _logger.info("IdentityChange event for gateway %s", session.gateway_id)

    def _dispatch_picture(self, session, cli, event):
        """Process profile picture change event."""
        _logger.info("Picture event for gateway %s", session.gateway_id)

    # ------------------------------------------------------------------
    # Public client operations (neonize 0.14.0)
    # ------------------------------------------------------------------

    def mark_read(self, gateway, message_ids, chat_jid, sender_jid, receipt_type="read", timestamp=None):
        """Mark the given messages as read/delivered on WhatsApp.

        Uses neonize's ``client.mark_read`` to send read receipts back to the
        sender, so the other contact sees blue ticks.
        """
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        jid_chat = token_to_jid(chat_jid)
        jid_sender = token_to_jid(sender_jid)
        from neonize.utils.enum import ReceiptType
        receipt = ReceiptType.READ if str(receipt_type).lower() == "read" else ReceiptType.DELIVERED
        ts = int(time.time()) if timestamp is None else int(timestamp)
        return session.client.mark_read(
            *message_ids,
            chat=jid_chat,
            sender=jid_sender,
            receipt=receipt,
            timestamp=ts,
        )

    def send_chat_presence(self, gateway, token, state, media):
        """Send chat presence (typing / recording) to a WhatsApp contact.

        ``state`` can be "composing" or "paused".  ``media`` can be "text" or
        "audio".
        """
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        jid = token_to_jid(token)
        from neonize.utils.enum import ChatPresence, ChatPresenceMedia
        state_map = {
            "composing": ChatPresence.CHAT_PRESENCE_COMPOSING,
            "paused": ChatPresence.CHAT_PRESENCE_PAUSED,
        }
        media_map = {
            "text": ChatPresenceMedia.CHAT_PRESENCE_MEDIA_TEXT,
            "audio": ChatPresenceMedia.CHAT_PRESENCE_MEDIA_AUDIO,
        }
        return session.client.send_chat_presence(
            jid,
            state_map.get(state, ChatPresence.CHAT_PRESENCE_COMPOSING),
            media_map.get(media, ChatPresenceMedia.CHAT_PRESENCE_MEDIA_TEXT),
        )

    def is_on_whatsapp(self, gateway, *numbers):
        """Check if the given phone numbers are registered on WhatsApp."""
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        return session.client.is_on_whatsapp(*numbers)

    @staticmethod
    def _read_client_identity(client):
        phone = ""
        jid = ""
        try:
            me = getattr(client, "me", None)
            if not me or not getattr(me, "JID", None) or not me.JID.User:
                me = client.get_me()
            if me and getattr(me, "JID", None):
                phone = me.JID.User or ""
                jid = jid_to_token(me.JID)
        except Exception as exc:
            _logger.warning("Could not read WhatsApp Web identity: %s", exc)
        return phone, jid

    def _persist_gateway(self, session, **vals):
        """Persist gateway state with retry on serialization failure.

        Concurrent updates to mail_gateway (e.g. connection check + initial
        sync running in parallel) can raise
        ``could not serialize access due to concurrent update``. We retry a few
        times so the connection state is not silently lost.
        """
        import time as _time
        last_exc = None
        for attempt in range(3):
            try:
                registry = odoo.modules.registry.Registry(session.dbname)
                with registry.cursor() as cr:
                    env = api.Environment(cr, SUPERUSER_ID, {})
                    gateway = env["mail.gateway"].sudo().browse(session.gateway_id)
                    if gateway.exists():
                        gateway.write(vals)
                return
            except Exception as exc:
                last_exc = exc
                msg = str(exc)
                if "could not serialize access" in msg or "SERIALIZATION_FAILURE" in msg:
                    _logger.warning(
                        "Serialization failure persisting gateway %s (attempt %d/3), retrying: %s",
                        session.gateway_id,
                        attempt + 1,
                        exc,
                    )
                    _time.sleep(0.3 * (attempt + 1))
                    continue
                _logger.exception(
                    "Failed to persist WhatsApp Web state for gateway %s",
                    session.gateway_id,
                )
                return
        _logger.exception(
            "Failed to persist WhatsApp Web state for gateway %s after 3 attempts: %s",
            session.gateway_id,
            last_exc,
        )

    def _dispatch_incoming(self, session, client, event):
        registry = odoo.modules.registry.Registry(session.dbname)
        with registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            gateway = env["mail.gateway"].sudo().browse(session.gateway_id)
            if not gateway.exists() or gateway.gateway_type != "whatsapp_web":
                return
            env["mail.gateway.whatsapp_web"].sudo()._receive_neonize_message(
                gateway, event, client=client
            )
            # Commit para que as mensagens recebidas sejam persistidas e
            # fiquem visíveis imediatamente em outras sessões/workers do Odoo
            # (sem precisar reiniciar o servidor).
            cr.commit()

    def _dispatch_history_sync(self, session, client, event):
        """Process a neonize HistorySync event and post messages to Odoo.

        The ``request_history_sync()`` call is asynchronous: the phone answers
        with older messages via this event instead of returning them directly.
        We parse each message and post it to Odoo via ``_receive_update``.
        """
        registry = odoo.modules.registry.Registry(session.dbname)
        with registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            gateway = env["mail.gateway"].sudo().browse(session.gateway_id)
            if not gateway.exists() or gateway.gateway_type != "whatsapp_web":
                return

            data = getattr(event, "Data", None)
            if data is None:
                _logger.warning(
                    "HistorySync event without Data for gateway %s",
                    session.gateway_id,
                )
                return

            sync_type = getattr(data, "SyncType", None) or getattr(data, "syncType", None)
            _logger.info(
                "HistorySync received for gateway %s, sync_type=%s",
                session.gateway_id,
                sync_type,
            )

            # Extrair a lista de mensagens (pode estar em diferentes atributos
            # dependendo da versão do neonize)
            messages = (
                getattr(data, "Messages", None)
                or getattr(data, "messages", None)
                or getattr(data, "Message", None)
                or []
            )
            if not messages:
                _logger.info(
                    "HistorySync event has no messages for gateway %s",
                    session.gateway_id,
                )
                return

            if not isinstance(messages, (list, tuple)):
                messages = [messages]

            parsed_count = 0
            service = env["mail.gateway.whatsapp_web"].sudo()

            # Coletar mensagens para waiters de fetch_chat_history (jid_token -> list)
            history_by_chat = {}

            for msg in messages:
                try:
                    info = getattr(msg, "Info", None)
                    raw_message = getattr(msg, "Message", None)
                    if info is None or raw_message is None:
                        continue

                    source = getattr(info, "MessageSource", None)
                    if source is None:
                        _logger.warning(
                            "HistorySync message without MessageSource, skipping"
                        )
                        continue

                    # Criar um evento sintético compatível com MessageEv para
                    # reusar o fluxo existente de _receive_neonize_message.
                    from types import SimpleNamespace

                    synthetic_event = SimpleNamespace()
                    synthetic_event.Info = info
                    synthetic_event.Message = raw_message

                    service._receive_neonize_message(
                        gateway, synthetic_event, client=client
                    )
                    parsed_count += 1

                    # Armazenar a mensagem parseada para eventuais waiters de
                    # fetch_chat_history que estejam aguardando este chat.
                    chat_jid = getattr(source, "Chat", None)
                    if chat_jid:
                        chat_token = jid_to_token(chat_jid)
                        if chat_token:
                            parsed = self._parse_history_message(msg)
                            if parsed:
                                history_by_chat.setdefault(chat_token, []).append(
                                    parsed
                                )
                except Exception as exc:
                    _logger.warning(
                        "Failed to parse HistorySync message: %s", exc
                    )

            # Sinalizar os waiters de fetch_chat_history para os chats afetados.
            if history_by_chat:
                with self._history_lock:
                    for chat_token, msgs in history_by_chat.items():
                        self._history_messages.setdefault(chat_token, []).extend(
                            msgs
                        )
                        event = self._history_events.get(chat_token)
                        if event:
                            event.set()

            _logger.info(
                "HistorySync processed %d messages for gateway %s",
                parsed_count,
                session.gateway_id,
            )
            cr.commit()

    def ensure_session(self, gateway, fresh=False):
        """Return a running session for ``gateway``, starting it if needed."""
        self._require_neonize()
        gateway.ensure_one()
        persisted = bool(gateway.whatsapp_web_session_data)
        session_path = self.session_path(gateway.id)
        old_session = None
        with self._lock:
            session = self._sessions.get(gateway.id)
            if session and session.is_alive() and not fresh:
                return session
            if session:
                old_session = session
                self._sessions.pop(gateway.id, None)
        if old_session:
            old_session.stop_requested = True
            if old_session.client is not None:
                try:
                    old_session.client.stop()
                except Exception as exc:
                    _logger.debug("Error stopping previous WhatsApp client: %s", exc)
            if old_session.thread and old_session.thread.is_alive():
                old_session.thread.join(timeout=3)
        paired = persisted and os.path.exists(session_path) and not fresh
        if not paired and fresh:
            # When forcing a fresh session, remove the persisted session files
            # so neonize starts a new pairing (QR code required).
            self._delete_session_files(session_path)
        session = _WhatsAppWebSession(
            gateway.id,
            gateway.env.cr.dbname,
            session_path,
            new_device=not paired,
        )
        session.state = "connecting"
        session.client = self._build_client(session)
        thread = threading.Thread(
            target=self._connect_thread,
            args=(session,),
            name=f"whatsapp-web-{gateway.id}",
            daemon=True,
        )
        session.thread = thread
        with self._lock:
            self._sessions[gateway.id] = session
        thread.start()
        return session

    def stop_session(self, gateway_id, logout=False, delete_session=False):
        """Stop the client of a gateway and optionally remove its session."""
        with self._lock:
            session = self._sessions.get(gateway_id)
        if not session:
            if delete_session:
                self._delete_session_files(self.session_path(gateway_id))
            return
        session.stop_requested = True
        client = session.client
        if client is not None:
            if logout:
                try:
                    client.logout()
                except Exception as exc:
                    _logger.warning(
                        "WhatsApp Web logout failed for gateway %s: %s",
                        gateway_id,
                        exc,
                    )
            try:
                client.stop()
            except Exception as exc:
                _logger.debug("Error stopping WhatsApp Web client: %s", exc)
        thread = session.thread
        if thread and thread.is_alive():
            thread.join(timeout=5)
        with self._lock:
            if self._sessions.get(gateway_id) is session and (
                not thread or not thread.is_alive()
            ):
                self._sessions.pop(gateway_id, None)
        if delete_session:
            self._delete_session_files(session.session_path)
        with session.lock:
            session.state = "disconnected"
            session.qr = None

    def ensure_connected_session(self, gateway, timeout=CONNECT_TIMEOUT):
        """Return a connected session or raise :class:`WhatsAppWebError`."""
        self._require_neonize()
        gateway.ensure_one()
        session = self.get_session(gateway.id)
        session_path = self.session_path(gateway.id)
        if not (session and session.is_alive()):
            if not gateway.whatsapp_web_session_data or not os.path.exists(
                session_path
            ):
                raise WhatsAppWebError(
                    "The WhatsApp Web gateway is not connected. "
                    "Click 'Get QR Code' and scan it with your phone."
                )
            session = self.ensure_session(gateway)

        deadline = time.time() + timeout
        while time.time() < deadline:
            with session.lock:
                state = session.state
                error = session.error
            if state == "connected":
                return session
            if state == "qr":
                raise WhatsAppWebError(
                    "The WhatsApp Web device is waiting for a QR code scan."
                )
            if state == "unauthenticated":
                raise WhatsAppWebError(
                    "The WhatsApp Web session expired. Scan the QR code again."
                )
            if state == "unreachable":
                raise WhatsAppWebError(
                    f"Could not connect to the WhatsApp servers: {error or ''}".strip()
                )
            if state == "disconnected":
                # The connection was lost (e.g. after a message was sent).
                # If we have a persisted session, try to reconnect automatically
                # without forcing a new pairing (keep the existing session files).
                if gateway.whatsapp_web_session_data and os.path.exists(session_path):
                    _logger.info(
                        "Reconnecting WhatsApp Web session for gateway %s",
                        gateway.id,
                    )
                    session = self.ensure_session(gateway, fresh=False)
                    continue
                raise WhatsAppWebError(
                    "The WhatsApp Web connection was interrupted. "
                    "Check the connection state in the gateway form."
                )
            if not session.is_alive():
                raise WhatsAppWebError(
                    error or "The WhatsApp Web connection was interrupted."
                )
            time.sleep(0.1)
        raise WhatsAppWebError("Timed out waiting for the WhatsApp Web connection.")

    def fetch_qr_code(self, gateway, refresh=False):
        """Return a tuple ``(qr_code, error_message)`` for the gateway."""
        self._require_neonize()
        gateway.ensure_one()
        session = self.get_session(gateway.id)
        if session and session.is_alive():
            with session.lock:
                expired = session.state == "unauthenticated"
                if session.state == "connected":
                    return None, (
                        "This WhatsApp Web gateway is already connected. "
                        "Disconnect it before requesting a new QR code."
                    )
                if session.qr and not refresh and not expired:
                    return session.qr, None
            if expired or refresh:
                self.stop_session(gateway.id, logout=False, delete_session=True)
                session = self.ensure_session(gateway, fresh=True)
        else:
            # Quando não há sessão ativa, sempre iniciar um novo pareamento
            # (fresh=True) para evitar reusar arquivos de sessão antigos ou
            # corrompidos que podem fazer o primeiro QR code falhar.
            # O segundo QR code funcionava porque o refresh=True forçava
            # a limpeza dos arquivos de sessão.
            session = self.ensure_session(gateway, fresh=True)

        with session.lock:
            previous_version = session.qr_version
        deadline = time.time() + QR_TIMEOUT
        while time.time() < deadline:
            with session.lock:
                if session.state == "connected":
                    return None, (
                        "This WhatsApp Web gateway is already connected. "
                        "Disconnect it before requesting a new QR code."
                    )
                if session.state == "unauthenticated":
                    return None, (
                        "The WhatsApp Web session has expired. "
                        "Try generating the QR code again."
                    )
                if session.state == "unreachable":
                    return None, (
                        "Could not connect to the WhatsApp servers: "
                        f"{session.error or ''}".strip()
                    )
                if session.qr and (
                    not refresh or session.qr_version > previous_version
                ):
                    return session.qr, None
            if not session.is_alive() and session.state not in ("qr", "connected"):
                return None, (
                    session.error
                    or "The connection to the WhatsApp servers was interrupted."
                )
            time.sleep(0.1)
        with session.lock:
            if session.qr:
                return session.qr, None
            if session.state == "unreachable" and session.error:
                return None, (
                    "Could not connect to the WhatsApp servers: "
                    f"{session.error}".strip()
                )
        return None, ("Timed out waiting for the WhatsApp QR code. Please try again.")

    def connection_state(self, gateway):
        """Return ``(state, error_message)`` for the gateway."""
        gateway.ensure_one()
        session = self.get_session(gateway.id)
        if not (session and session.is_alive()):
            if not gateway.whatsapp_web_session_data:
                return "disconnected", None
            if not os.path.exists(self.session_path(gateway.id)):
                return "disconnected", None
            self._require_neonize()
            session = self.ensure_session(gateway)
            deadline = time.time() + CONNECT_TIMEOUT
            while time.time() < deadline:
                with session.lock:
                    state = session.state
                    error = session.error
                if state != "connecting":
                    break
                if not session.is_alive():
                    break
                time.sleep(0.1)
        with session.lock:
            state = session.state
            error = session.error
        if state == "unreachable":
            return None, (
                "Could not connect to the WhatsApp servers: " f"{error or ''}".strip()
            )
        if state == "qr" and gateway.whatsapp_web_session_data:
            # The stored session was not accepted and WhatsApp is asking for
            # a new pairing.
            return "unauthenticated", None
        return state or "disconnected", None

    def get_info(self, gateway):
        """Return account information for a connected gateway."""
        gateway.ensure_one()
        session = self.get_session(gateway.id)
        if not session or not session.is_alive():
            return None
        with session.lock:
            if session.state != "connected":
                return None
            phone = session.phone_number
            jid = session.jid
        if not phone and session.client is not None:
            phone, jid = self._read_client_identity(session.client)
            with session.lock:
                session.phone_number = phone
                session.jid = jid
        marker = gateway.whatsapp_web_session_data
        if not marker:
            marker = json.dumps({"connected": True, "jid": jid, "phoneNumber": phone})
        return {"phoneNumber": phone or "", "sessionData": marker}

    def run_manager_method(self, method, gateway, params):
        """Execute a manager operation and return a JSON serialisable result.

        This is a wrapper around the module-level `_run_manager_method` function
        to allow calling from the service class.
        """
        return _run_manager_method(self, method, gateway, gateway.id, params)

    def _log_client_methods(self, client, gateway_id, channel_token):
        """Log dos métodos disponíveis no client neonize para diagnóstico."""
        methods = [m for m in dir(client) if not m.startswith("_")]
        _logger.debug(
            "Client neonize para gateway %s tem %d métodos: %s",
            gateway_id,
            len(methods),
            ", ".join(sorted(methods)),
        )
        # Log atributos que podem conter grupo info
        for attr in ["groups", "group_metadata", "get_group_info", "list_groups", "group_info", "groups_info"]:
            if hasattr(client, attr):
                try:
                    val = getattr(client, attr)
                    _logger.info(
                        "Cliente neonize gateway %s tem atributo '%s' = %s (tipo=%s)",
                        gateway_id,
                        attr,
                        val if not callable(val) else "<callable>",
                        type(val).__name__,
                    )
                except Exception as exc:
                    _logger.debug(
                        "Não foi acessar atributo %s do client gateway %s: %s",
                        attr,
                        gateway_id,
                        exc,
                    )

    def _read_group_name(self, group_info):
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

    def get_group_subject(self, gateway, channel_token):
        """Obter o subject (nome) de um grupo do WhatsApp via neonize.

        Retorna o subject (string) ou None se não conseguir obter.
        Tenta reconectar a sessão se ela não estiver ativa.

        O neonize 0.12+ expõe o nome do grupo através de:
        - ``client.get_group_info(jid)`` → :class:`GroupInfo.GroupName`
        - ``client.get_joined_groups()`` → lista de :class:`GroupInfo` para
          todos os grupos do usuário logado
        """
        gateway.ensure_one()
        session = self.get_session(gateway.id)
        if not session or not session.is_alive():
            _logger.warning(
                "Sessão não ativa para gateway %s. Tentando reconectar para obter subject do grupo %s",
                gateway.id,
                channel_token,
            )
            try:
                session = self.ensure_session(gateway, fresh=False)
            except Exception as reconnect_exc:
                _logger.warning(
                    "Não foi possível reconectar sessão para gateway %s: %s",
                    gateway.id,
                    reconnect_exc,
                )
                return None
        with session.lock:
            if session.state != "connected":
                _logger.warning(
                    "Sessão não conectada para gateway %s (estado=%s). Tentando reconectar para obter subject do grupo %s",
                    gateway.id,
                    session.state,
                    channel_token,
                )
                try:
                    session = self.ensure_session(gateway, fresh=False)
                    with session.lock:
                        state = session.state
                        client = session.client
                    if state != "connected":
                        _logger.warning(
                            "Sessão ainda não conectada após reconexão para gateway %s (estado=%s)",
                            gateway.id,
                            state,
                        )
                        return None
                except Exception as reconnect_exc:
                    _logger.warning(
                        "Não foi possível reconectar sessão para gateway %s: %s",
                        gateway.id,
                        reconnect_exc,
                    )
                    return None
            else:
                client = session.client
        if not client:
            _logger.warning(
                "Cliente neonize não disponível para gateway %s",
                gateway.id,
            )
            return None

        # Converter token para JID
        try:
            jid = token_to_jid(channel_token)
        except Exception as exc:
            _logger.warning(
                "Não foi converter token %s para JID: %s", channel_token, exc
            )
            return None

        _logger.info(
            "Tentando obter subject do grupo %s com JID: User=%s Server=%s",
            channel_token,
            getattr(jid, "User", "?"),
            getattr(jid, "Server", "?"),
        )

        # Método 1: get_group_info(jid) → GroupInfo.GroupName
        if hasattr(client, "get_group_info"):
            try:
                info = client.get_group_info(jid)
                subject = self._read_group_name(info)
                if subject:
                    _logger.info(
                        "Group subject obtido via get_group_info para %s: %s",
                        channel_token,
                        subject,
                    )
                    return subject
                _logger.warning(
                    "get_group_info retornou vazio para %s (info=%s)",
                    channel_token,
                    info,
                )
            except Exception as exc:
                _logger.warning(
                    "get_group_info falhou para %s: %s", channel_token, exc
                )

        # Método 2: get_joined_groups() → buscar o grupo na lista de grupos do usuário
        if hasattr(client, "get_joined_groups"):
            try:
                joined = client.get_joined_groups() or []
                jid_str = str(jid)
                user_only = getattr(jid, "User", None) or channel_token.split("@")[0]
                for g in joined:
                    g_jid = getattr(g, "JID", None) or getattr(g, "jid", None)
                    g_name = self._read_group_name(g)
                    if g_jid and str(g_jid) == jid_str:
                        if g_name:
                            _logger.info(
                                "Group subject obtido via get_joined_groups para %s: %s",
                                channel_token,
                                g_name,
                            )

                            # Appending group message to messages list
                            # This allows _process_update to create a message in Odoo
                            messages.append({
                                "id": f"group_{jid}",
                                "from": "",
                                "to": channel_token,
                                "timestamp": int(time.time()),
                                "fromMe": False,
                                "type": "text",
                                "body": f"Grupo: {g_name}",
                                "is_group": True,
                            })
                            _logger.info(
                                "Mensagem de grupo adicionada via get_joined_groups para %s: %s",
                                channel_token,
                                g_name,
                            )                    # Também tentar comparar apenas o User (número) quando o JID
                    # completo não bater por causa do servidor (@g.us vs @c.us)
                    if not g_name and g_jid and str(g_jid).endswith("@g.us"):
                        g_user = str(g_jid).split("@")[0]
                        if g_user == user_only:
                            g_name = self._read_group_name(g)
                            if g_name:
                                _logger.info(
                                    "Group subject obtido via get_joined_groups (user match) para %s: %s",
                                    channel_token,
                                    g_name,
                                )
                                # Grupo ja processado, sem necessidade de retorno
            except Exception as exc:
                _logger.warning(
                    "get_joined_groups falhou para %s: %s", channel_token, exc
                )

        _logger.warning(
            "Não foi possível obter subject do grupo %s via neonize - nenhum método retornou subject válido",
            channel_token,
        )
        return None

    def list_groups(self, gateway):
        """Listar todos os grupos do WhatsApp Web do usuário logado.

        Retorna uma lista de dicionários com as chaves ``jid`` e ``name``
        para cada grupo participado pela conta conectada.  Requer que a
        sessão esteja conectada.

        Usa ``client.get_joined_groups()`` do neonize 0.12+.
        """
        gateway.ensure_one()
        session = self.get_session(gateway.id)
        if not session or not session.is_alive():
            try:
                session = self.ensure_session(gateway, fresh=False)
            except Exception as reconnect_exc:
                _logger.warning(
                    "Não foi possível reconectar sessão para gateway %s: %s",
                    gateway.id,
                    reconnect_exc,
                )
                return []
        with session.lock:
            if session.state != "connected":
                _logger.warning(
                    "Sessão não conectada para gateway %s (estado=%s)",
                    gateway.id,
                    session.state,
                )
                return []
            client = session.client
        _logger.info("Métodos disponíveis no client neonize (list_groups): %s", [m for m in dir(client) if not m.startswith("_")])

        if not client or not hasattr(client, "get_joined_groups"):
            _logger.warning(
                "Cliente neonize não disponível ou não suporta get_joined_groups para gateway %s",
                gateway.id,
            )
            return []
        try:
            joined = client.get_joined_groups() or []
            _logger.info("get_joined_groups retornou %d grupos brutos", len(joined))
        except Exception as exc:
            _logger.exception(
                "get_joined_groups falhou para gateway %s: %s", gateway.id, exc
            )
            return []
        groups = []
        for g in joined:
            jid = getattr(g, "JID", None) or getattr(g, "jid", None)
            name = self._read_group_name(g)
            _logger.debug("Grupo bruto: jid=%s, name=%s", jid, name)
            if jid:
                groups.append({"jid": str(jid), "name": name or str(jid)})
        _logger.info(
            "Listados %d grupos via get_joined_groups para gateway %s",
            len(groups),
            gateway.id,
        )
        return groups

    def send_text(self, gateway, token, body):
        """Send a plain text WhatsApp message.

        Antes de enviar, valida se o número existe no WhatsApp via
        ``is_on_whatsapp``. Se o ``send_message`` falhar com
        ``unknown server c.us`` (contato não reconhecido pelo cliente
        WhatsApp Web), tenta enviar usando apenas o número puro (sem
        sufixo de servidor) como fallback.
        """
        self._require_neonize()
        _logger.info(
            "Sending WhatsApp text to %s via gateway %s", token, gateway.id
        )
        session = self.ensure_connected_session(gateway)
        with session.lock:
            _logger.info(
                "WhatsApp session state before send: %s (gateway %s)",
                session.state,
                gateway.id,
            )
        jid = token_to_jid(token)

        # Extrair apenas o número (dígitos) para fallback e validação
        phone_digits = re.sub(r"\D", "", token)

        # Validar se o número existe no WhatsApp (quando possível)
        try:
            if hasattr(session.client, "is_on_whatsapp") and phone_digits:
                check = session.client.is_on_whatsapp(phone_digits)
                if check:
                    status = getattr(check[0], "Status", None) or getattr(
                        check[0], "status", None
                    )
                    _logger.info(
                        "is_on_whatsapp(%s) = %s", phone_digits, status
                    )
        except Exception as exc:
            _logger.debug(
                "is_on_whatsapp falhou para %s: %s", phone_digits, exc
            )

        # Tentativa 1: enviar com JID completo (ex: 5511975776558@c.us)
        try:
            response = session.client.send_message(jid, body)
            with session.lock:
                _logger.info(
                    "WhatsApp session state after send: %s (gateway %s)",
                    session.state,
                    gateway.id,
                )
            return response
        except Exception as exc:
            exc_str = str(exc)
            if "unknown server" in exc_str:
                _logger.warning(
                    "send_message falhou com 'unknown server' para %s, "
                    "tentando fallback com número puro %s",
                    jid,
                    phone_digits,
                )
                # Tentativa 2: enviar com número puro (sem @c.us)
                try:
                    response = session.client.send_message(
                        phone_digits, body
                    )
                    with session.lock:
                        _logger.info(
                            "WhatsApp session state after send (fallback): %s "
                            "(gateway %s)",
                            session.state,
                            gateway.id,
                        )
                    return response
                except Exception as exc2:
                    with session.lock:
                        _logger.info(
                            "WhatsApp session state after send failed: %s "
                            "(gateway %s)",
                            session.state,
                            gateway.id,
                        )
                    raise exc2
            # Re-lançar exceções não relacionadas a "unknown server"
            with session.lock:
                _logger.info(
                    "WhatsApp session state after send failed: %s (gateway %s)",
                    session.state,
                    gateway.id,
                )
            raise

    def send_media(
        self,
        gateway,
        token,
        data,
        media_type,
        filename=None,
        mimetype=None,
        caption=None,
    ):
        """Send a media attachment through the connected client.

        neonize 0.14.0 does not have a generic ``send_media`` anymore, so we
        dispatch to the type-specific builders (``send_image``, ``send_video``,
        ``send_audio``, ``send_document``, ``send_sticker``).  Each accepts the
        raw media bytes as the ``file`` argument.
        """
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        jid = token_to_jid(token)
        client = session.client
        try:
            if media_type == "image":
                return client.send_image(jid, data, caption=caption)
            if media_type == "video":
                return client.send_video(jid, data, caption=caption)
            if media_type == "audio":
                return client.send_audio(jid, data, ptt=False)
            if media_type == "sticker":
                return client.send_sticker(jid, data)
            return client.send_document(
                jid,
                data,
                caption=caption,
                filename=filename,
                mimetype=mimetype,
            )
        except (FileNotFoundError, OSError) as exc:
            raise WhatsAppWebError(
                "Sending this media type requires ffmpeg/ffprobe installed "
                "on the Odoo server."
            ) from exc
        except Exception as exc:
            if "ffmpeg" in str(exc).lower() or "ffprobe" in str(exc).lower():
                raise WhatsAppWebError(
                    "Sending this media type requires ffmpeg/ffprobe installed "
                    "on the Odoo server."
                ) from exc
            raise

    def send_album(
        self,
        gateway,
        token,
        files,
        caption=None,
    ):
        """Send an album of images/videos through the connected client.

        ``files`` is a list of raw media bytes.  Returns a list of responses.
        """
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        jid = token_to_jid(token)
        client = session.client
        try:
            return client.send_album(jid, files, caption=caption)
        except Exception as exc:
            _logger.warning("Failed to send WhatsApp album to %s: %s", token, exc)
            raise

    def send_contact(
        self,
        gateway,
        token,
        contact_name,
        contact_number,
    ):
        """Send a contact card through the connected client."""
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        jid = token_to_jid(token)
        client = session.client
        try:
            return client.send_contact(jid, contact_name, contact_number)
        except Exception as exc:
            _logger.warning(
                "Failed to send WhatsApp contact to %s: %s", token, exc
            )
            raise

    def get_profile_picture(self, gateway, token):
        """Get the profile picture URL/info for a WhatsApp contact.

        Returns a dict with the picture info or None on failure.
        """
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        jid = token_to_jid(token)
        client = session.client
        try:
            info = client.get_profile_picture(jid)
            return {
                "id": getattr(info, "ID", ""),
                "url": getattr(info, "URL", ""),
                "is_valid": bool(getattr(info, "IsValid", False)),
            }
        except Exception as exc:
            _logger.warning(
                "Failed to get WhatsApp profile picture for %s: %s", token, exc
            )
            return None

    # ------------------------------------------------------------------
    # Additional neonize 0.14.0 operations
    # ------------------------------------------------------------------

    def pin_message(self, gateway, token, message_id, duration_seconds=0):
        """Pin a message in a chat.

        neonize 0.14.0 requires ``pin_message(chat_jid, sender_jid, message_id,
        seconds)``.  The sender JID is the connected account's own JID.
        """
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        jid = token_to_jid(token)
        client = session.client
        # Resolve the connected account's JID to use as sender_jid.
        sender_jid = getattr(getattr(client, "me", None), "JID", None)
        if sender_jid is None:
            try:
                sender_jid = client.get_me().JID
            except Exception:
                sender_jid = jid
        try:
            return client.pin_message(jid, sender_jid, message_id, duration_seconds)
        except Exception as exc:
            _logger.warning(
                "Failed to pin WhatsApp message %s: %s", message_id, exc
            )
            raise

    def archive_chat(self, gateway, token, archive=True):
        """Archive or unarchive a chat.

        neonize 0.14.0 exposes this via ``client.chat_settings.put_archived``.
        """
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        jid = token_to_jid(token)
        client = session.client
        try:
            return client.chat_settings.put_archived(jid, archive)
        except Exception as exc:
            _logger.warning(
                "Failed to archive/unarchive chat %s: %s", token, exc
            )
            raise

    def mute_chat(self, gateway, token, mute=True, duration_seconds=None):
        """Mute or unmute a chat.

        neonize 0.14.0 exposes this via ``client.chat_settings.put_muted_until``.
        ``duration_seconds`` of None means mute indefinitely; muting with 0
        seconds unmutes.
        """
        self._require_neonize()
        from datetime import timedelta

        session = self.ensure_connected_session(gateway)
        jid = token_to_jid(token)
        client = session.client
        try:
            if mute:
                if duration_seconds:
                    until = timedelta(seconds=duration_seconds)
                else:
                    # Indefinite mute: far future.
                    until = timedelta.max
            else:
                until = timedelta(0)
            return client.chat_settings.put_muted_until(jid, until)
        except Exception as exc:
            _logger.warning(
                "Failed to mute/unmute chat %s: %s", token, exc
            )
            raise

    def block_contact(self, gateway, token, block=True):
        """Block or unblock a contact.

        neonize 0.14.0 exposes this via ``client.update_blocklist`` with
        :class:`~neonize.utils.enum.BlocklistAction`.
        """
        self._require_neonize()
        from neonize.utils.enum import BlocklistAction

        session = self.ensure_connected_session(gateway)
        jid = token_to_jid(token)
        client = session.client
        try:
            action = BlocklistAction.BLOCK if block else BlocklistAction.UNBLOCK
            return client.update_blocklist(jid, action)
        except Exception as exc:
            _logger.warning(
                "Failed to block/unblock contact %s: %s", token, exc
            )
            raise

    def _update_group_participants(self, gateway, group_token, participant_tokens, action):
        """Update group participants using neonize's ``update_group_participants``.

        neonize 0.14.0 replaced the separate add/remove/promote/demote methods
        with a single ``update_group_participants(jid, participants, action)``
        taking a :class:`~neonize.utils.enum.ParticipantChange` value.
        """
        self._require_neonize()
        from neonize.utils.enum import ParticipantChange

        session = self.ensure_connected_session(gateway)
        group_jid = token_to_jid(group_token)
        client = session.client
        jids = [token_to_jid(t) for t in participant_tokens]
        try:
            return client.update_group_participants(group_jid, jids, action)
        except Exception as exc:
            _logger.warning(
                "Failed to update group participants for %s: %s", group_token, exc
            )
            raise

    def add_group_participants(self, gateway, group_token, participant_tokens):
        """Add participants to a group."""
        return self._update_group_participants(
            gateway, group_token, participant_tokens,
            ParticipantChange.ADD,
        )

    def remove_group_participants(self, gateway, group_token, participant_tokens):
        """Remove participants from a group."""
        return self._update_group_participants(
            gateway, group_token, participant_tokens,
            ParticipantChange.REMOVE,
        )

    def promote_group_participants(self, gateway, group_token, participant_tokens):
        """Promote participants to admins in a group."""
        return self._update_group_participants(
            gateway, group_token, participant_tokens,
            ParticipantChange.PROMOTE,
        )

    def demote_group_participants(self, gateway, group_token, participant_tokens):
        """Demote admins to regular participants in a group."""
        return self._update_group_participants(
            gateway, group_token, participant_tokens,
            ParticipantChange.DEMOTE,
        )

    def get_group_participants(self, gateway, group_token):
        """Get participants of a WhatsApp group.

        Returns a list of dictionaries with keys: jid, name, pushname, lid,
        is_admin, is_super_admin.
        """
        self._require_neonize()
        try:
            session = self.ensure_connected_session(gateway)
        except WhatsAppWebError as exc:
            _logger.warning(
                "Gateway %s not connected: %s", gateway.id, exc
            )
            raise UserError(_("Gateway não conectado: %s") % exc)
        
        group_jid = token_to_jid(group_token)
        client = session.client
        
        # Log available methods for debugging
        methods = [m for m in dir(client) if not m.startswith("_")]
        _logger.info(
            "Client neonize methods for gateway %s (get_group_participants): %s",
            gateway.id,
            ", ".join(sorted([m for m in methods if "group" in m.lower()])),
        )
        
        try:
            # Try get_group_info first (returns GroupInfo with participants)
            if hasattr(client, "get_group_info"):
                _logger.info("Chamando client.get_group_info para %s", group_jid)
                info = client.get_group_info(group_jid)
                _logger.info("get_group_info retornou: %s (tipo: %s)", info, type(info).__name__)
                if info:
                    # Log all attributes of the returned object
                    attrs = [a for a in dir(info) if not a.startswith("_")]
                    _logger.info("Atributos do GroupInfo: %s", attrs)
                    for attr in ["Participants", "participants", "GroupParticipants", "group_participants"]:
                        val = getattr(info, attr, None)
                        if val is not None:
                            _logger.info("  %s = %s (len=%s)", attr, val, len(val) if hasattr(val, '__len__') else 'N/A')
                return self._parse_group_info(info)
            # Try group_metadata attribute
            if hasattr(client, "group_metadata"):
                _logger.info("Chamando client.group_metadata para %s", group_jid)
                metadata = client.group_metadata(group_jid)
                _logger.info("group_metadata retornou: %s (tipo: %s)", metadata, type(metadata).__name__)
                if metadata:
                    attrs = [a for a in dir(metadata) if not a.startswith("_")]
                    _logger.info("Atributos do GroupMetadata: %s", attrs)
                return self._parse_group_metadata(metadata)
            _logger.warning(
                "Cliente neonize não suporta get_group_info ou group_metadata para gateway %s",
                gateway.id,
            )
            return []
        except Exception as exc:
            _logger.exception(
                "Failed to get group participants for %s", group_token
            )
            raise UserError(_("Erro ao buscar participantes: %s") % exc)

    def _parse_group_info(self, group_info):
        """Parse GroupInfo object to extract participants."""
        participants = []
        if not group_info:
            return participants
        
        # Try different possible attributes for participants
        for attr in ["Participants", "participants", "GroupParticipants", "group_participants"]:
            parts = getattr(group_info, attr, None)
            if parts:
                for p in parts:
                    participants.append(self._parse_participant(p))
                break
        
        return participants

    def _parse_group_metadata(self, metadata):
        """Parse GroupMetadata object to extract participants."""
        participants = []
        if not metadata:
            return participants
        
        for attr in ["Participants", "participants"]:
            parts = getattr(metadata, attr, None)
            if parts:
                for p in parts:
                    participants.append(self._parse_participant(p))
                break
        
        return participants

    @staticmethod
    def _extract_str(val):
        """Extrair string limpa de um valor que pode ser objeto protobuf."""
        if val is None:
            return ""
        if isinstance(val, str):
            return val
        # Para objetos protobuf, tenta extrair atributos comuns diretamente
        for attr in ["User", "Name", "Value", "jid", "name", "Lid", "Server", "PushName"]:
            try:
                inner = getattr(val, attr, None)
            except Exception:
                continue
            if inner is not None:
                if isinstance(inner, str):
                    return inner
                # Recursivamente tenta extrair
                result = WhatsAppWebManager._extract_str(inner)
                if result:
                    return result
        # Fallback: str do objeto
        s = str(val).strip()
        if s:
            return s
        return ""

    def _extract_phone_from_raw(self, raw):
        """Extrair apenas dígitos de telefone de qualquer objeto bruto."""
        if raw is None:
            return ""
        if isinstance(raw, str):
            return re.sub(r'\D', '', raw)
        # Tenta extrair atributos que contenham o telefone
        for attr in ["User", "user", "JID", "jid", "Number", "number", "Phone", "phone"]:
            try:
                val = getattr(raw, attr, None)
            except Exception:
                continue
            if val is not None:
                result = self._extract_phone_from_raw(val)
                if result:
                    return result
        # Fallback: str do objeto e extrair dígitos
        s = str(raw)
        digits = re.sub(r'\D', '', s)
        if digits and len(digits) >= 8:
            return digits
        return ""

    def _parse_participant(self, participant):
        """Parse a single participant object from a WhatsApp group."""
        _logger.debug(
            "Parsing participant raw: %r (type: %s)", participant, type(participant).__name__
        )

        # Extrair telefone e JID
        phone = ""
        jid_str = ""
        server = ""

        # Tenta JID direto
        jid_obj = (
            getattr(participant, "JID", None)
            or getattr(participant, "jid", None)
            or getattr(participant, "ID", None)
            or getattr(participant, "id", None)
        )

        if jid_obj:
            if isinstance(jid_obj, str):
                jid_str = jid_obj
                parts = jid_str.split("@")
                if len(parts) == 2:
                    server = parts[1]
                    if server != "lid":
                        phone = re.sub(r'\D', '', parts[0])
            else:
                # Tenta User e Server separadamente (protobuf JID object)
                user = getattr(jid_obj, "User", None) or getattr(jid_obj, "user", None)
                server_obj = getattr(jid_obj, "Server", None) or getattr(jid_obj, "server", None)

                user_str = self._extract_str(user) if user else ""
                server = self._extract_str(server_obj) if server_obj else ""

                # Pular JIDs de @lid (Linked Device ID) - não são números de telefone
                if server == "lid":
                    _logger.debug("Ignorando JID @lid (Linked Device): %s", user_str)
                    phone = ""
                    jid_str = jid_str or user_str
                elif user_str and server:
                    jid_str = f"{user_str}@{server}"
                    phone = re.sub(r'\D', '', user_str)
                elif user_str:
                    jid_str = user_str
                    phone = re.sub(r'\D', '', user_str)
                else:
                    jid_str = self._extract_str(jid_obj)
                    phone = self._extract_phone_from_raw(jid_obj)

        # Se ainda não tem telefone, tenta extrair de todo o objeto (mas pular @lid)
        if not phone:
            extracted = self._extract_phone_from_raw(participant)
            # Só usar se não parecer um @lid
            if extracted and len(extracted) >= 8:
                phone = extracted

        # Validar: telefone deve ter pelo menos 8 dígitos
        if phone and len(phone) >= 8:
            phone = phone
        else:
            phone = ""

        # Nome: tenta PushName primeiro, depois Name
        pushname = (
            getattr(participant, "PushName", None)
            or getattr(participant, "pushname", None)
        )
        name = (
            getattr(participant, "Name", None)
            or getattr(participant, "name", None)
        )

        extracted_name = self._extract_str(pushname) or self._extract_str(name) or ""

        # Se não tem nome e tem telefone válido, tentar buscar via API do WhatsApp
        if not extracted_name and phone:
            try:
                name_from_api = self._get_contact_name_from_api(participant)
                if name_from_api:
                    extracted_name = name_from_api
            except Exception as exc:
                _logger.debug("Não foi possível buscar nome via API para %s: %s", phone, exc)

        # Se não tem nome, usar o telefone como nome fallback
        if not extracted_name and phone:
            extracted_name = f"WhatsApp {phone}"

        # Construir JID final: se não tem jid_str mas tem telefone, montar @c.us
        if not jid_str and phone:
            jid_str = f"{phone}@c.us"
        elif jid_str and not jid_str.endswith("@c.us") and not jid_str.endswith("@g.us"):
            # Se tem jid_str mas não tem servidor válido, adicionar @c.us
            if "@" not in jid_str:
                jid_str = f"{jid_str}@c.us"

        _logger.debug(
            "Parsed participant: jid=%s, server=%s, phone=%s, name=%r",
            jid_str, server, phone, extracted_name,
        )

        return {
            "jid": jid_str,
            "name": extracted_name,
            "pushname": self._extract_str(pushname) or "",
            "lid": self._extract_str(
                getattr(participant, "LID", None) or getattr(participant, "lid", None)
            ) or "",
            "phone": phone,
            "is_admin": bool(
                getattr(participant, "IsAdmin", None)
                or getattr(participant, "is_admin", None)
                or getattr(participant, "Admin", None)
                or getattr(participant, "admin", None)
            ),
            "is_super_admin": bool(
                getattr(participant, "IsSuperAdmin", None)
                or getattr(participant, "is_super_admin", None)
            ),
        }

    def _get_contact_name_from_api(self, participant):
        """Tenta buscar o nome do contato via API do WhatsApp."""
        # Tenta extrair o JID para buscar perfil
        jid_obj = (
            getattr(participant, "JID", None)
            or getattr(participant, "jid", None)
            or getattr(participant, "ID", None)
            or getattr(participant, "id", None)
        )
        if not jid_obj:
            return ""

        # Tenta obter o nome via is_on_whatsapp ou get_profile_picture
        # O neonize pode ter métodos para isso
        try:
            # Se o participante tem um atributo direto com nome
            for attr in ["Name", "name", "PushName", "pushname", "FormattedName", "formatted_name"]:
                val = getattr(participant, attr, None)
                if val:
                    result = self._extract_str(val)
                    if result:
                        return result
        except Exception:
            pass

        return ""


    def set_group_subject(self, gateway, group_token, subject):
        """Set the group subject/name.

        neonize 0.14.0 exposes this via ``client.set_group_name``.
        """
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        group_jid = token_to_jid(group_token)
        client = session.client
        try:
            return client.set_group_name(group_jid, subject)
        except Exception as exc:
            _logger.warning(
                "Failed to set group subject for %s: %s", group_token, exc
            )
            raise

    def set_disappearing_timer(self, gateway, token, timer_seconds):
        """Set disappearing message timer for a chat."""
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        jid = token_to_jid(token)
        client = session.client
        try:
            from datetime import timedelta
            return client.set_disappearing_timer(jid, timedelta(seconds=timer_seconds))
        except Exception as exc:
            _logger.warning(
                "Failed to set disappearing timer for %s: %s", token, exc
            )
            raise

    def get_business_profile(self, gateway, token):
        """Get business profile info for a contact."""
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        jid = token_to_jid(token)
        client = session.client
        try:
            profile = client.get_business_profile(jid)
            return {
                "address": getattr(profile, "Address", ""),
                "email": getattr(profile, "Email", ""),
                "website": getattr(profile, "Website", ""),
                "categories": [c for c in getattr(profile, "Categories", [])],
                "description": getattr(profile, "Description", ""),
            }
        except Exception as exc:
            _logger.warning(
                "Failed to get business profile for %s: %s", token, exc
            )
            return None

    def get_privacy_settings(self, gateway):
        """Get privacy settings for the connected account."""
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        client = session.client
        try:
            settings = client.get_privacy_settings()
            return {
                "last_seen": getattr(settings, "LastSeen", ""),
                "profile_picture": getattr(settings, "ProfilePicture", ""),
                "about": getattr(settings, "About", ""),
                "status": getattr(settings, "Status", ""),
                "groups": getattr(settings, "Groups", ""),
                "live_location": getattr(settings, "LiveLocation", ""),
            }
        except Exception as exc:
            _logger.warning(
                "Failed to get privacy settings for gateway %s: %s", gateway.id, exc
            )
            return None


    def _parse_chat_history(self, history):
        """Parse chat history response from neonize into message dicts."""
        messages = []
        if not history:
            return messages
        for item in history:
            try:
                msg = self._parse_history_message(item)
                if msg:
                    messages.append(msg)
            except Exception as exc:
                _logger.warning("Erro ao parsear mensagem do histórico: %s", exc)
        return messages



    def fetch_chat_history(self, gateway, channel_token, limit=100, before_id=None):
        """Fetch message history from a WhatsApp chat.

        Args:
            gateway: mail.gateway record
            channel_token: WhatsApp JID token (e.g., "5511999999999@c.us" or "1234567890@g.us")
            limit: Maximum number of messages to fetch (default 100)
            before_id: Fetch messages before this message ID (for pagination)

        Returns:
            List of message dictionaries or empty list on failure.
        """
        self._require_neonize()
        gateway.ensure_one()
        session = self.get_session(gateway.id)
        if not session or not session.is_alive():
            try:
                session = self.ensure_session(gateway, fresh=False)
            except Exception as reconnect_exc:
                _logger.warning(
                    "Não foi possível reconectar sessão para gateway %s: %s",
                    gateway.id,
                    reconnect_exc,
                )
                return []
        with session.lock:
            if session.state != "connected":
                _logger.warning(
                    "Sessão não conectada para gateway %s (estado=%s)",
                    gateway.id,
                    session.state,
                )
                return []
            client = session.client
        if not client:
            _logger.warning(
                "Cliente neonize não disponível para gateway %s",
                gateway.id,
            )
            return []

        _logger.info("Métodos disponíveis no client neonize (fetch_chat_history): %s", [m for m in dir(client) if not m.startswith("_")])

        # Converter token para JID
        try:
            jid = token_to_jid(channel_token)
        except Exception as exc:
            _logger.warning(
                "Não foi converter token %s para JID: %s", channel_token, exc
            )
            return []

        _logger.info(
            "Buscando histórico do chat %s (limit=%s, before_id=%s)",
            channel_token,
            limit,
            before_id,
        )

        # Tentar diferentes métodos do neonize para obter histórico
        messages = []

        # Método 1: request_history_sync (neonize 0.13+)
        # Este método solicita o histórico de mensagens do chat
        try:
            # Converter before_id para formato adequado se fornecido
            before_msg_id = None
            if before_id:
                before_msg_id = str(before_id)

            # Chamar request_history_sync com limite máximo.
            # O neonize 0.14.0 exige message_id como argumento posicional
            # obrigatório. Quando não há before_id, usamos uma string vazia
            # para indicar "sem mensagem de referência" (busca as mais recentes).
            # request_history_sync é ASSÍNCRONO: o retorno é apenas um
            # SendResponse (ACK), sem as mensagens. As mensagens chegam depois
            # via evento HistorySyncEv, tratado por _dispatch_history_sync, que
            # armazena as mensagens em self._history_messages e sinaliza
            # self._history_events[chat_token].
            ref_message_id = before_msg_id if before_msg_id else ""
            _logger.info(
                "Chamando request_history_sync(jid=%s, message_id=%s, from_me=False, count=%s)",
                jid,
                ref_message_id,
                limit,
            )

            # Registrar waiter para este chat antes de solicitar o histórico,
            # para não perder o evento HistorySyncEv que chega de forma
            # assíncrona.
            waiter_event = threading.Event()
            with self._history_lock:
                self._history_events[channel_token] = waiter_event
                self._history_messages.setdefault(channel_token, [])

            try:
                response = client.request_history_sync(
                    jid,
                    ref_message_id,
                    from_me=False,
                    timestamp=int(time.time()),
                    count=limit,
                )

                _logger.info(
                    "request_history_sync response: %s (tipo: %s) - aguardando mensagens via HistorySyncEv",
                    response,
                    type(response).__name__,
                )

                # Aguardar as mensagens chegarem via HistorySyncEv (timeout: 30s)
                wait_timeout = 30.0
                got_event = waiter_event.wait(timeout=wait_timeout)
                if not got_event:
                    _logger.warning(
                        "Timeout aguardando HistorySyncEv para %s após %ss",
                        channel_token,
                        wait_timeout,
                    )

                # Coletar mensagens armazenadas para este chat
                with self._history_lock:
                    messages = list(self._history_messages.get(channel_token, []))
                    # Limitar ao limite solicitado
                    if limit and len(messages) > limit:
                        messages = messages[:limit]
                    # Limpar o waiter após o uso
                    self._history_messages.pop(channel_token, None)
                    self._history_events.pop(channel_token, None)

                _logger.info(
                    "Obtidas %d mensagens via HistorySyncEv para %s",
                    len(messages),
                    channel_token,
                )
                if messages:
                    return messages

            except Exception as exc:
                _logger.exception(
                    "request_history_sync falhou para %s: %s", channel_token, exc
                )
            finally:
                # Garantir limpeza do waiter mesmo em caso de erro
                with self._history_lock:
                    self._history_messages.pop(channel_token, None)
                    self._history_events.pop(channel_token, None)

        except Exception as exc:
            _logger.exception(
                "request_history_sync falhou para %s: %s", channel_token, exc
            )

        # Se não houver mensagens via HistorySyncEv, continuar para o
        # próximo método (fallback para grupos).

        # Método 2: get_joined_groups + get_group_info (apenas para grupos)
        # Este método é acionado se request_history_sync não retornou mensagens
        # parseáveis, ou se o grupo não estiver no histórico solicitado
        if not messages and hasattr(client, "get_joined_groups"):
            try:
                joined = client.get_joined_groups() or []
                # Buscar o grupo correspondente no resultado
                for g in joined:
                    g_jid = getattr(g, "JID", None) or getattr(g, "jid", None)
                    if g_jid and str(g_jid) == str(jid):
                        # Obter info do grupo
                        if hasattr(client, "get_group_info"):
                            info = client.get_group_info(g_jid)
                            if info:
                                name = self._read_group_name(info)
                                if name:
                                    # Retornar mensagem indicando o grupo encontrado
                                    messages.append({
                                        "id": f"group_{jid}",
                                        "from": "",
                                        "to": channel_token,
                                        "timestamp": int(time.time()),
                                        "fromMe": False,
                                        "type": "text",
                                        "body": f"Grupo: {name}",
                                        "is_group": True,
                                    })
                                    _logger.info(
                                        "Obtida mensagem do grupo %s via get_joined_groups/get_group_info",
                                        channel_token,
                                    )
                                    return messages
            except Exception as exc:
                _logger.warning(
                    "get_joined_groups/get_group_info falhou para %s: %s", channel_token, exc
                )

        _logger.warning(
            "Nenhum método de histórico disponível no neonize 0.14.0 para gateway %s",
            gateway.id,
        )
        return messages

    def _parse_history_message(self, msg):
        """Parse a single history message into a dict."""
        if not msg:
            return None

        # Verificar se este é um objeto NameSetBy (metadados de nome do grupo)
        # Em vez de uma mensagem de chat
        name_set_by = getattr(msg, "NameSetBy", None)
        if name_set_by:
            # Este é metadado de nome do grupo, não uma mensagem de chat
            _logger.debug(
                "Objeto NameSetBy detectado em _parse_history_message, ignorando"
            )
            return None

        info = getattr(msg, "Info", None)
        message = getattr(msg, "Message", None)
        if not info or not message:
            return None

        # Extrair ID da mensagem
        msg_id = getattr(info, "ID", "") or ""
        timestamp = getattr(info, "Timestamp", 0)

        # Extrair remetente
        source = getattr(info, "MessageSource", None)
        sender_jid = None
        if source:
            sender_jid = getattr(source, "SenderAlt", None) or getattr(source, "Sender", None)
        sender_token = jid_to_token(sender_jid) if sender_jid else ""

        # Extrair chat
        chat_jid = getattr(source, "Chat", None) if source else None
        chat_token = jid_to_token(chat_jid) if chat_jid else ""

        is_from_me = bool(getattr(source, "IsFromMe", False)) if source else False
        is_group = bool(getattr(source, "IsGroup", False)) if source else False

        # Extrair conteúdo da mensagem
        body = ""
        msg_type = "text"
        caption = ""
        mimetype = ""
        file_name = ""
        media_bytes = None
        location = None
        contacts = None

        # Unwrap wrappers (ephemeral, view_once, etc.)
        from odoo.addons.mail_gateway_whatsapp_web.models.mail_gateway_whatsapp_web import (
            _unwrap_neonize_message, NEONIZE_WRAPPER_FIELDS, NEONIZE_MEDIA_FIELDS
        )
        message = _unwrap_neonize_message(message)

        field_names = {field.name for field, _value in message.ListFields()}

        if "conversation" in field_names or message.conversation:
            body = message.conversation or ""
        elif "extendedTextMessage" in field_names:
            extended = message.extendedTextMessage
            body = extended.text or ""
        else:
            for proto_field, kind in NEONIZE_MEDIA_FIELDS.items():
                if proto_field in field_names:
                    media_field = getattr(message, proto_field)
                    msg_type = kind
                    caption = getattr(media_field, "caption", "") or ""
                    mimetype = getattr(media_field, "mimetype", "") or ""
                    file_name = getattr(media_field, "fileName", "") or getattr(media_field, "title", "") or ""
                    # Nota: download de mídia do histórico pode não estar disponível
                    break
            if "locationMessage" in field_names:
                msg_type = "location"
                location = message.locationMessage
            elif "contactMessage" in field_names:
                msg_type = "contacts"
                contact = message.contactMessage
                contacts = [{
                    "name": {"formatted_name": contact.displayName or "Contact"}
                }]
            elif "contactsArrayMessage" in field_names:
                msg_type = "contacts"
                contacts_array = message.contactsArrayMessage
                contacts = [{
                    "name": {"formatted_name": c.displayName or "Contact"}
                } for c in contacts_array.contacts]

        return {
            "id": msg_id,
            "from": sender_token,
            "to": chat_token or sender_token,
            "timestamp": timestamp,
            "fromMe": is_from_me,
            "type": msg_type,
            "body": body,
            "caption": caption,
            "mimetype": mimetype,
            "fileName": file_name,
            "media_bytes": media_bytes,
            "location": location,
            "contacts": contacts,
            "is_group": is_group,
        }

    def set_privacy_setting(self, gateway, setting_name, value):
        """Set a privacy setting."""
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        client = session.client
        try:
            from neonize.utils.enum import PrivacySettingType, PrivacySetting
            return client.set_privacy_setting(
                PrivacySettingType[setting_name.upper()], PrivacySetting[value.upper()]
            )
        except Exception as exc:
            _logger.warning(
                "Failed to set privacy setting %s for gateway %s: %s",
                setting_name, gateway.id, exc
            )
            raise

    def reject_call(self, gateway, call_id, from_token):
        """Reject an incoming call."""
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        from_jid = token_to_jid(from_token)
        client = session.client
        try:
            return client.reject_call(from_jid, call_id)
        except Exception as exc:
            _logger.warning(
                "Failed to reject call %s: %s", call_id, exc
            )
            raise

    def send_presence(self, gateway, presence):
        """Send presence update (available/unavailable)."""
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        client = session.client
        try:
            from neonize.utils.enum import Presence
            return client.send_presence(Presence[presence.upper()])
        except Exception as exc:
            _logger.warning(
                "Failed to send presence %s: %s", presence, exc
            )
            raise

    def get_profile_picture_info(self, gateway, token):
        """Get profile picture info with options."""
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        jid = token_to_jid(token)
        client = session.client
        try:
            from neonize.proto.Neonize_pb2 import GetProfilePictureParams
            extra = GetProfilePictureParams(preview=True)
            info = client.get_profile_picture(jid, extra)
            return {
                "id": getattr(info, "ID", ""),
                "url": getattr(info, "URL", ""),
                "preview_url": getattr(info, "Preview", ""),
                "is_valid": bool(getattr(info, "IsValid", False)),
            }
        except Exception as exc:
            _logger.warning(
                "Failed to get profile picture info for %s: %s", token, exc
            )
            return None

    # ------------------------------------------------------------------
    # Initial sync methods (contacts + message history)
    # ------------------------------------------------------------------

    def get_all_contacts(self, gateway):
        """Fetch all contacts from the connected WhatsApp account.

        NOTE: neonize 0.14.0 does not have a direct method to list all contacts.
        This method extracts contacts from:
        1. Joined groups (participants)
        2. Chat history (people we've messaged)

        Args:
            gateway: mail.gateway record

        Returns:
            List of dicts with keys: jid, name, pushname, phone, is_business, etc.
        """
        self._require_neonize()
        gateway.ensure_one()
        session = self.get_session(gateway.id)
        if not session or not session.is_alive():
            try:
                session = self.ensure_session(gateway, fresh=False)
            except Exception as reconnect_exc:
                _logger.warning(
                    "Não foi possível reconectar sessão para gateway %s: %s",
                    gateway.id,
                    reconnect_exc,
                )
                return []
        with session.lock:
            if session.state != "connected":
                _logger.warning(
                    "Sessão não conectada para gateway %s (estado=%s)",
                    gateway.id,
                    session.state,
                )
                return []
            client = session.client
        if not client:
            _logger.warning(
                "Cliente neonize não disponível para gateway %s",
                gateway.id,
            )
            return []

        contacts = []
        seen_phones = set()

        _logger.info("Métodos disponíveis no client neonize: %s", [m for m in dir(client) if not m.startswith("_")])

        # Método 1: Extrair contatos dos grupos participados (get_joined_groups)
        try:
            if hasattr(client, "get_joined_groups"):
                _logger.info("Obtendo contatos via get_joined_groups (participantes dos grupos)")
                joined = client.get_joined_groups() or []
                for group in joined:
                    group_jid = getattr(group, "JID", None) or getattr(group, "jid", None)
                    if not group_jid:
                        continue
                    # Get group participants
                    try:
                        group_info = client.get_group_info(group_jid) if hasattr(client, "get_group_info") else None
                        if group_info:
                            participants = self._parse_group_info(group_info)
                            for p in participants:
                                phone = p.get("phone", "")
                                if phone and phone not in seen_phones:
                                    seen_phones.add(phone)
                                    contacts.append({
                                        "jid": p.get("jid", f"{phone}@c.us"),
                                        "phone": phone,
                                        "name": p.get("name", "") or f"WhatsApp {phone}",
                                        "pushname": p.get("pushname", ""),
                                        "is_business": False,
                                        "verified_name": "",
                                        "notify": "",
                                    })
                    except Exception as exc:
                        _logger.debug("Erro ao obter participantes do grupo %s: %s", group_jid, exc)
        except Exception as exc:
            _logger.warning("Falha ao extrair contatos dos grupos: %s", exc)

        # Método 2: Extrair contatos do histórico de chats (request_history_sync)
        # Não é possível listar todos os chats diretamente, mas podemos tentar
        # obter histórico de alguns chats conhecidos

        # Método 3: Tentar get_user_devices para obter contatos do dispositivo
        try:
            if hasattr(client, "get_user_devices"):
                _logger.info("Tentando get_user_devices para gateway %s", gateway.id)
                devices = client.get_user_devices() or []
                _logger.info("get_user_devices retornou %d dispositivos", len(devices))
                for device in devices:
                    jid_obj = getattr(device, "JID", None) or getattr(device, "jid", None)
                    if jid_obj:
                        parsed = self._parse_contact(device)
                        if parsed:
                            phone = parsed.get("phone", "")
                            if phone and phone not in seen_phones:
                                seen_phones.add(phone)
                                contacts.append(parsed)
        except Exception as exc:
            _logger.debug("get_user_devices falhou: %s", exc)

        # Método 4: Tentar get_me para obter o próprio usuário
        try:
            if hasattr(client, "get_me"):
                _logger.info("Tentando get_me para gateway %s", gateway.id)
                me = client.get_me()
                if me:
                    parsed = self._parse_contact(me)
                    if parsed:
                        phone = parsed.get("phone", "")
                        if phone and phone not in seen_phones:
                            seen_phones.add(phone)
                            contacts.append(parsed)
        except Exception as exc:
            _logger.debug("get_me falhou: %s", exc)

        _logger.info("Total de contatos únicos encontrados: %d", len(contacts))
        return contacts

    def _parse_contact(self, contact):
        """Parse a contact object from neonize into a dict."""
        if not contact:
            return None

        # Extrair JID
        jid_obj = (
            getattr(contact, "JID", None)
            or getattr(contact, "jid", None)
            or getattr(contact, "ID", None)
            or getattr(contact, "id", None)
        )

        jid_str = ""
        phone = ""
        server = ""
        if jid_obj:
            if isinstance(jid_obj, str):
                jid_str = jid_obj
                parts = jid_str.split("@")
                if len(parts) == 2:
                    server = parts[1]
                    if server != "lid":
                        phone = re.sub(r"\D", "", parts[0])
            else:
                user = getattr(jid_obj, "User", None) or getattr(jid_obj, "user", None)
                server_obj = getattr(jid_obj, "Server", None) or getattr(jid_obj, "server", None)
                user_str = self._extract_str(user) if user else ""
                server = self._extract_str(server_obj) if server_obj else ""

                # Pular JIDs de @lid (Linked Device ID) - não são números de telefone
                if server == "lid":
                    _logger.debug("Ignorando JID @lid (Linked Device): %s", user_str)
                    phone = ""
                    jid_str = jid_str or user_str
                elif user_str and server:
                    jid_str = f"{user_str}@{server}"
                    phone = re.sub(r"\D", "", user_str)
                elif user_str:
                    jid_str = user_str
                    phone = re.sub(r"\D", "", user_str)
                else:
                    jid_str = self._extract_str(jid_obj)
                    phone = self._extract_phone_from_raw(jid_obj)

        if not phone or len(phone) < 8:
            return None

        # Nome
        pushname = (
            getattr(contact, "PushName", None)
            or getattr(contact, "pushname", None)
        )
        name = (
            getattr(contact, "Name", None)
            or getattr(contact, "name", None)
            or getattr(contact, "FormattedName", None)
            or getattr(contact, "formatted_name", None)
        )

        extracted_name = self._extract_str(pushname) or self._extract_str(name) or ""

        # Se não tem nome, usar o telefone como nome fallback
        if not extracted_name and phone:
            extracted_name = f"WhatsApp {phone}"

        # Verificar se é business
        is_business = bool(
            getattr(contact, "IsBusiness", None)
            or getattr(contact, "is_business", None)
            or getattr(contact, "Business", None)
        )

        return {
            "jid": jid_str or f"{phone}@c.us",
            "phone": phone,
            "name": extracted_name,
            "pushname": self._extract_str(pushname) or "",
            "is_business": is_business,
            "verified_name": self._extract_str(
                getattr(contact, "VerifiedName", None)
                or getattr(contact, "verified_name", None)
            ) or "",
            "notify": self._extract_str(
                getattr(contact, "Notify", None)
                or getattr(contact, "notify", None)
            ) or "",
        }

    def perform_initial_sync(self, gateway, limit_per_chat=50):
        """Perform initial sync of contacts and message history on first connection.

        This method:
        1. Fetches all contacts from WhatsApp and creates/updates res.partner records
        2. Fetches all groups and creates/updates discuss.channel records
        3. Fetches recent message history for each chat (groups and contacts)
        4. Marks the gateway as having completed initial sync

        Args:
            gateway: mail.gateway record
            limit_per_chat: Maximum messages to fetch per chat (default 50)

        Returns:
            Dict with sync statistics
        """
        self._require_neonize()
        gateway.ensure_one()

        stats = {
            "contacts_synced": 0,
            "groups_synced": 0,
            "channels_created": 0,
            "channels_updated": 0,
            "messages_synced": 0,
            "errors": [],
        }

        _logger.info("Iniciando sincronização inicial para gateway %s", gateway.id)

        # 1. Sincronizar contatos
        try:
            _logger.info("Chamando get_all_contacts...")
            contacts = self.get_all_contacts(gateway)
            _logger.info("get_all_contacts retornou: %d contatos", len(contacts))
            if contacts:
                for c in contacts[:5]:  # Log first 5
                    _logger.info("  Contato: phone=%s, name=%s, jid=%s", c.get('phone'), c.get('name'), c.get('jid'))
            else:
                _logger.warning("NENHUM CONTATO ENCONTRADO!")

            registry = odoo.modules.registry.Registry(gateway.env.cr.dbname)
            with registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                gw = env["mail.gateway"].sudo().browse(gateway.id)
                Partner = env["res.partner"].sudo()
                PartnerGatewayChannel = env["res.partner.gateway.channel"].sudo()

                for contact in contacts:
                    phone = contact.get("phone", "")
                    name = contact.get("name", "") or contact.get("pushname", "") or f"WhatsApp {phone}"
                    jid = contact.get("jid", f"{phone}@c.us")

                    # Buscar ou criar parceiro pelo telefone
                    partner = Partner.search([
                        ("phone_sanitized", "=", "+" + phone)
                    ], limit=1)

                    if not partner:
                        partner = Partner.search([
                            ("phone_sanitized", "=", phone)
                        ], limit=1)

                    if not partner:
                        # Criar novo parceiro
                        partner = Partner.create({
                            "name": name,
                            "phone": "+" + phone,
                            "mobile": "+" + phone,
                            "is_company": False,
                            "type": "contact",
                        })
                        _logger.info("Criado parceiro %s para telefone %s", partner.id, phone)

                    # Atualizar nome se estiver vazio ou genérico
                    if not partner.name or partner.name == f"WhatsApp {phone}":
                        partner.write({"name": name})

                    # Vincular ao gateway
                    existing_link = PartnerGatewayChannel.search([
                        ("partner_id", "=", partner.id),
                        ("gateway_id", "=", gw.id),
                    ], limit=1)

                    if not existing_link:
                        PartnerGatewayChannel.create({
                            "name": gw.name,
                            "partner_id": partner.id,
                            "gateway_id": gw.id,
                            "gateway_token": jid,
                        })
                        stats["contacts_synced"] += 1
                    else:
                        # Atualizar token se mudou
                        if existing_link.gateway_token != jid:
                            existing_link.write({"gateway_token": jid})

                cr.commit()
                _logger.info("Contatos sincronizados: %d", stats["contacts_synced"])

        except Exception as exc:
            _logger.exception("Erro ao sincronizar contatos para gateway %s", gateway.id)
            stats["errors"].append(f"Contatos: {exc}")

        # 2. Sincronizar grupos
        try:
            _logger.info("Chamando list_groups...")
            groups = self.list_groups(gateway)
            _logger.info("list_groups retornou: %d grupos", len(groups))
            if groups:
                for g in groups[:5]:  # Log first 5
                    _logger.info("  Grupo: jid=%s, name=%s", g.get('jid'), g.get('name'))
            else:
                _logger.warning("NENHUM GRUPO ENCONTRADO!")

            registry = odoo.modules.registry.Registry(gateway.env.cr.dbname)
            with registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                gw = env["mail.gateway"].sudo().browse(gateway.id)
                Channel = env["discuss.channel"].sudo()

                for group in groups:
                    jid = group.get("jid", "")
                    name = group.get("name", "") or jid

                    if not jid or not jid.endswith("@g.us"):
                        continue

                    # Buscar ou criar canal para o grupo
                    channel = Channel.search([
                        ("gateway_id", "=", gw.id),
                        ("gateway_channel_token", "=", jid),
                    ], limit=1)

                    if not channel:
                        # Criar canal do grupo
                        members = []
                        for user in gw.member_ids:
                            if user.partner_id:
                                members.append(Command.create({"partner_id": user.partner_id.id}))
                        current_user = env.user
                        if current_user.partner_id and current_user.partner_id.id not in [m[2]["partner_id"] for m in members if m[2].get("partner_id")]:
                            members.append(Command.create({"partner_id": current_user.partner_id.id}))

                        channel = Channel.create({
                            "name": name,
                            "channel_type": "gateway",
                            "gateway_id": gw.id,
                            "gateway_channel_token": jid,
                            "whatsapp_group_subject": name,
                            "channel_member_ids": members,
                        })
                        stats["channels_created"] += 1
                        _logger.info("Criado canal para grupo %s (%s)", jid, name)
                    else:
                        # Atualizar nome se mudou
                        if channel.name != name:
                            channel.write({"name": name})
                            stats["channels_updated"] += 1
                        if channel.whatsapp_group_subject != name:
                            channel.write({"whatsapp_group_subject": name})
                            stats["channels_updated"] += 1

                    stats["groups_synced"] += 1

                cr.commit()
                _logger.info("Grupos sincronizados: %d", stats["groups_synced"])

        except Exception as exc:
            _logger.exception("Erro ao sincronizar grupos para gateway %s", gateway.id)
            stats["errors"].append(f"Grupos: {exc}")

        # 3. Sincronizar histórico de mensagens para todos os canais
        try:
            registry = odoo.modules.registry.Registry(gateway.env.cr.dbname)
            with registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                gw = env["mail.gateway"].sudo().browse(gateway.id)
                Channel = env["discuss.channel"].sudo()
                Service = env["mail.gateway.whatsapp_web"].sudo()

                channels = Channel.search([
                    ("gateway_id", "=", gw.id),
                    ("channel_type", "=", "gateway"),
                    ("gateway_channel_token", "!=", False),
                ])

                _logger.info("Canais encontrados para gateway %s: %d", gw.id, len(channels))
                for ch in channels:
                    _logger.info("  Canal: id=%s, name=%s, token=%s", ch.id, ch.name, ch.gateway_channel_token)

                _logger.info("Sincronizando histórico para %d canais", len(channels))

                for channel in channels:
                    channel_token = channel.gateway_channel_token
                    if not channel_token:
                        continue

                    try:
                        history = self.fetch_chat_history(gw, channel_token, limit=limit_per_chat)
                    except Exception as exc:
                        stats["errors"].append(f"Histórico canal {channel.name}: {exc}")
                        continue

                    if not history:
                        continue

                    _logger.info("Obtidas %d mensagens do histórico para canal %s", len(history), channel.id)

                    for msg in history:
                        msg_id = msg.get("id")
                        if not msg_id:
                            continue

                        # Verificar se já existe
                        existing_notif = env["mail.notification"].sudo().search([
                            ("gateway_message_id", "=", msg_id),
                            ("gateway_channel_id", "=", channel.id),
                        ], limit=1)

                        if existing_notif:
                            continue

                        # Para mensagens enviadas por nós (fromMe), o contato
                        # do canal é o destinatário (to/chat), não o remetente.
                        # Caso contrário, usa o remetente (from).
                        is_from_me = bool(msg.get("fromMe"))
                        if is_from_me:
                            contact_wa_id = msg.get("to") or msg.get("chat_token") or ""
                            contact_name = (msg.get("to") or msg.get("chat_token") or "").split("@")[0]
                        else:
                            contact_wa_id = msg.get("from", "")
                            contact_name = msg.get("from", "")

                        # Preparar update payload
                        update = {
                            "messages": [msg],
                            "contacts": [{
                                "wa_id": contact_wa_id,
                                "profile": {
                                    "name": contact_name,
                                },
                            }],
                        }

                        try:
                            Service._receive_update(channel, update)
                            # Verificar se a notificação foi criada
                            new_notif = env["mail.notification"].sudo().search([
                                ("gateway_message_id", "=", msg_id),
                                ("gateway_channel_id", "=", channel.id),
                            ], limit=1)

                            if new_notif and new_notif.mail_message_id:
                                stats["messages_synced"] += 1
                        except Exception as exc:
                            stats["errors"].append(f"Msg {msg_id} canal {channel.name}: {exc}")

                cr.commit()
                _logger.info("Mensagens sincronizadas: %d", stats["messages_synced"])

        except Exception as exc:
            _logger.exception("Erro ao sincronizar histórico para gateway %s", gateway.id)
            stats["errors"].append(f"Histórico: {exc}")

        # 4. Marcar sincronização inicial como concluída
        try:
            registry = odoo.modules.registry.Registry(gateway.env.cr.dbname)
            with registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                gw = env["mail.gateway"].sudo().browse(gateway.id)
                gw.write({"whatsapp_web_initial_sync_done": True})
                cr.commit()
        except Exception as exc:
            _logger.warning("Erro ao marcar sincronização inicial como concluída: %s", exc)

        _logger.info(
            "Sincronização inicial concluída para gateway %s: %s",
            gateway.id,
            stats,
        )
        return stats


class _OwnerRPCServer(ThreadingHTTPServer):
    """Loopback server exposing the owner manager to the other workers."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, manager, token):
        super().__init__(("127.0.0.1", 0), _OwnerRPCHandler)
        self.manager = manager
        self.token = token

    def dispatch(self, payload):
        method = payload.get("method")
        params = payload.get("params") or {}
        gateway_id = payload.get("gateway_id")
        dbname = payload.get("dbname")
        if method == "stop_session":
            return _run_manager_method(
                self.manager, method, None, gateway_id, params
            )
        if not dbname:
            raise WhatsAppWebError(
                "Missing database name for the WhatsApp Web request."
            )
        registry = odoo.modules.registry.Registry(dbname)
        with registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            gateway = env["mail.gateway"].sudo().browse(gateway_id)
            if not gateway.exists():
                raise WhatsAppWebError(
                    "The WhatsApp Web gateway no longer exists."
                )
            return _run_manager_method(
                self.manager, method, gateway, gateway_id, params
            )


class _OwnerRPCHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        _logger.debug("WhatsApp Web RPC: " + format, *args)

    def _send_json(self, status, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        token = self.headers.get("X-WhatsApp-Token", "")
        if not hmac.compare_digest(token, self.server.token):
            self._send_json(403, {"ok": False, "error": "Forbidden"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            result = self.server.dispatch(payload)
        except WhatsAppWebError as exc:
            self._send_json(
                200,
                {
                    "ok": False,
                    "error": str(exc),
                    "error_type": "WhatsAppWebError",
                },
            )
            return
        except Exception as exc:
            _logger.exception("WhatsApp Web RPC operation failed")
            self._send_json(
                200,
                {"ok": False, "error": str(exc), "error_type": "exception"},
            )
            return
        self._send_json(200, {"ok": True, "result": result})


class _OwnerUnavailable(Exception):
    """The owner worker could not be reached (e.g. it was recycled)."""


class WhatsAppWebManagerProxy:
    """Route WhatsApp Web operations to the worker owning the neonize clients.

    The first worker calling a WhatsApp Web operation takes an exclusive
    ``flock`` on a file in the sessions directory, loads neonize and serves
    requests on a random loopback port.  The other workers (and later calls in
    the same worker) use that loopback endpoint.  If the owner worker dies,
    the kernel releases the lock and the next caller takes over.
    """

    def __init__(self):
        self._lock = threading.RLock()
        self._owner_manager = None
        self._owner_server = None
        self._lock_fd = None

    def _lock_path(self):
        return os.path.join(_shared_sessions_dir(), _MANAGER_LOCK_FILENAME)

    def _info_path(self):
        return os.path.join(_shared_sessions_dir(), _MANAGER_INFO_FILENAME)

    def _read_owner_info(self):
        try:
            with open(self._info_path(), encoding="utf-8") as handle:
                info = json.load(handle)
        except (OSError, ValueError):
            return None
        if not isinstance(info, dict) or not info.get("port") or not info.get(
            "token"
        ):
            return None
        return info

    def _write_owner_info(self, port, token):
        path = self._info_path()
        tmp_path = f"{path}.{os.getpid()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump({"pid": os.getpid(), "port": port, "token": token}, handle)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)

    def _become_owner(self):
        """Try to acquire ownership; return the local manager on success."""
        fd = os.open(self._lock_path(), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return None
        try:
            manager = WhatsAppWebManager()
            token = secrets.token_urlsafe(32)
            server = _OwnerRPCServer(manager, token)
            thread = threading.Thread(
                target=server.serve_forever,
                name="whatsapp-web-rpc",
                daemon=True,
            )
            thread.start()
            self._write_owner_info(server.server_address[1], token)
        except Exception:
            os.close(fd)
            raise
        self._lock_fd = fd
        self._owner_manager = manager
        self._owner_server = server
        _logger.info(
            "Worker %s now owns the WhatsApp Web clients (loopback port %s)",
            os.getpid(),
            server.server_address[1],
        )
        return manager

    def _resolve_target(self):
        with self._lock:
            if self._owner_manager is not None:
                return "local", self._owner_manager
            manager = self._become_owner()
            if manager is not None:
                return "local", manager
        deadline = time.time() + 3
        while True:
            info = self._read_owner_info()
            if info:
                return "remote", info
            if time.time() >= deadline:
                return "wait", None
            time.sleep(0.05)

    @staticmethod
    def _remote_call(info, payload, timeout):
        request = urlrequest.Request(
            f"http://127.0.0.1:{int(info['port'])}/rpc",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-WhatsApp-Token": info["token"],
                "Connection": "close",
            },
            method="POST",
        )
        try:
            with urlrequest.urlopen(request, timeout=timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            raise _OwnerUnavailable(str(exc)) from exc
        if not body.get("ok"):
            message = body.get("error") or "WhatsApp Web operation failed"
            if body.get("error_type") == "WhatsAppWebError":
                raise WhatsAppWebError(message)
            raise RuntimeError(message)
        return body.get("result")

    @staticmethod
    def _wrap_result(method, result):
        if method in ("fetch_qr_code", "connection_state"):
            return tuple(result) if isinstance(result, (list, tuple)) else result
        if method in ("send_text", "send_media"):
            response_id = ""
            if isinstance(result, dict):
                response_id = result.get("id") or ""
            return SimpleNamespace(ID=response_id, id=response_id)
        if method == "is_on_whatsapp":
            # Convert protobuf responses to serializable dicts.
            serializable = []
            for item in result or []:
                serializable.append(
                    {
                        "jid": getattr(item, "JID", None) and str(item.JID),
                        "registered": bool(getattr(item, "Registered", False)),
                    }
                )
            return serializable
        if method in ("send_album", "send_contact", "get_profile_picture",
                      "mark_read", "send_chat_presence",
                      "pin_message", "archive_chat",
                      "mute_chat", "block_contact", "add_group_participants",
                      "remove_group_participants", "promote_group_participants",
                      "demote_group_participants", "set_group_subject",
                      "set_disappearing_timer", "get_business_profile",
                      "get_privacy_settings", "set_privacy_setting",
                      "reject_call", "send_presence", "get_profile_picture_info",
                      "get_group_participants", "list_groups",
                      "fetch_chat_history", "perform_initial_sync"):
            return result
        return result

    def _call(
        self,
        method,
        gateway=None,
        gateway_id=None,
        dbname=None,
        timeout=RPC_TIMEOUT,
        **params,
    ):
        if gateway is not None:
            gateway.ensure_one()
            gateway_id = gateway.id
            dbname = dbname or gateway.env.cr.dbname
        _logger.info("WhatsAppWebManagerProxy._call: method=%s, gateway_id=%s, dbname=%s", method, gateway_id, dbname)
        payload = {
            "method": method,
            "gateway_id": gateway_id,
            "dbname": dbname,
            "params": params,
        }
        last_error = None
        for _attempt in range(3):
            kind, target = self._resolve_target()
            _logger.info("WhatsAppWebManagerProxy._call: attempt=%s, kind=%s", _attempt, kind)
            if kind == "local":
                _logger.info("WhatsAppWebManagerProxy._call: executing locally")
                result = _run_manager_method(
                    target,
                    method,
                    None if method == "stop_session" else gateway,
                    gateway_id,
                    params,
                )
                _logger.info("WhatsAppWebManagerProxy._call: local result=%s", result)
                return self._wrap_result(method, result)
            if kind == "remote":
                _logger.info("WhatsAppWebManagerProxy._call: executing remotely")
                try:
                    result = self._remote_call(target, payload, timeout)
                    _logger.info("WhatsAppWebManagerProxy._call: remote result=%s", result)
                except _OwnerUnavailable as exc:
                    last_error = exc
                    _logger.warning("WhatsAppWebManagerProxy._call: owner unavailable: %s", exc)
                    time.sleep(0.1)
                    continue
                return self._wrap_result(method, result)
            time.sleep(0.1)
        raise WhatsAppWebError(
            "Could not reach the WhatsApp Web client service "
            f"({last_error or 'no owner worker available'}). Please try again."
        )

    # -- public manager API ---------------------------------------------
    def fetch_qr_code(self, gateway, refresh=False):
        return self._call(
            "fetch_qr_code", gateway=gateway, refresh=bool(refresh)
        )

    def connection_state(self, gateway):
        return self._call("connection_state", gateway=gateway)

    def get_info(self, gateway):
        return self._call("get_info", gateway=gateway)

    def send_text(self, gateway, token, body):
        return self._call(
            "send_text", gateway=gateway, token=token, body=body
        )

    def send_media(
        self,
        gateway,
        token,
        data,
        media_type,
        filename=None,
        mimetype=None,
        caption=None,
    ):
        return self._call(
            "send_media",
            gateway=gateway,
            token=token,
            data=base64.b64encode(bytes(data or b"")).decode("ascii"),
            media_type=media_type,
            filename=filename,
            mimetype=mimetype,
            caption=caption,
        )

    def mark_read(
        self,
        gateway,
        message_ids,
        chat_jid,
        sender_jid,
        receipt_type="read",
        timestamp=None,
    ):
        return self._call(
            "mark_read",
            gateway=gateway,
            message_ids=list(message_ids),
            chat_jid=chat_jid,
            sender_jid=sender_jid,
            receipt_type=receipt_type,
            timestamp=timestamp,
        )

    def send_chat_presence(self, gateway, token, state, media):
        return self._call(
            "send_chat_presence",
            gateway=gateway,
            token=token,
            state=state,
            media=media,
        )

    def is_on_whatsapp(self, gateway, *numbers):
        return self._call(
            "is_on_whatsapp",
            gateway=gateway,
            numbers=list(numbers),
        )

    def send_album(self, gateway, token, files, caption=None):
        return self._call(
            "send_album",
            gateway=gateway,
            token=token,
            files=[base64.b64encode(bytes(f or b"")).decode("ascii") for f in files],
            caption=caption,
        )

    def send_contact(self, gateway, token, contact_name, contact_number):
        return self._call(
            "send_contact",
            gateway=gateway,
            token=token,
            contact_name=contact_name,
            contact_number=contact_number,
        )

    def get_profile_picture(self, gateway, token):
        return self._call(
            "get_profile_picture",
            gateway=gateway,
            token=token,
        )

    def stop_session(self, gateway_id, logout=False, delete_session=False):
        return self._call(
            "stop_session",
            gateway_id=gateway_id,
            logout=bool(logout),
            delete_session=bool(delete_session),
        )

    def get_session(self, gateway_id):
        """Return the session for the given gateway, or None.

        Resolves the WhatsAppWebManager owner (local or remote) and returns
        the session object.  Returns None when no session is running for this
        gateway.
        """
        kind, target = self._resolve_target()
        if kind == "local":
            manager = target
            return manager.get_session(gateway_id)
        if kind == "remote":
            # Quando o owner está em outro worker, não podemos acessar a
            # sessão diretamente.  Retornamos None e o caller deverá tentar
            # reconectar localmente.
            return None
        return None

    def get_client(self, gateway_id):
        """Return the neonize client for the given gateway, or None.

        Resolves the WhatsAppWebManager owner (local or remote) and returns
        the underlying neonize client instance.  Returns None when no client
        is running for this gateway.
        """
        session = self.get_session(gateway_id)
        return session.client if session else None

    def get_group_subject(self, gateway, channel_token):
        """Obter o subject de um grupo do WhatsApp via RPC para o owner worker.

        Delegates to WhatsAppWebManager.get_group_subject which runs on the
        owner worker where the neonize client is available.
        """
        return self._call(
            "get_group_subject",
            gateway=gateway,
            channel_token=channel_token,
        )

    def list_groups(self, gateway):
        """Listar todos os grupos do WhatsApp Web via RPC para o owner worker.

        Delegates to WhatsAppWebManager.list_groups which runs on the owner
        worker where the neonize client is available.
        """
        return self._call(
            "list_groups",
            gateway=gateway,
        )

    def get_group_participants(self, gateway, group_token):
        """Get participants of a WhatsApp group via RPC for the owner worker.

        Delegates to WhatsAppWebManager.get_group_participants which runs on the
        owner worker where the neonize client is available.
        """
        return self._call(
            "get_group_participants",
            gateway=gateway,
            group_token=group_token,
        )

    def pin_message(self, gateway, token, message_id, duration_seconds=0):
        """Pin a message in a chat."""
        return self._call(
            "pin_message",
            gateway=gateway,
            token=token,
            message_id=message_id,
            duration_seconds=duration_seconds,
        )

    def archive_chat(self, gateway, token, archive=True):
        """Archive or unarchive a chat."""
        return self._call(
            "archive_chat",
            gateway=gateway,
            token=token,
            archive=archive,
        )

    def mute_chat(self, gateway, token, mute=True, duration_seconds=None):
        """Mute or unmute a chat."""
        return self._call(
            "mute_chat",
            gateway=gateway,
            token=token,
            mute=mute,
            duration_seconds=duration_seconds,
        )

    def block_contact(self, gateway, token, block=True):
        """Block or unblock a contact."""
        return self._call(
            "block_contact",
            gateway=gateway,
            token=token,
            block=block,
        )

    def add_group_participants(self, gateway, group_token, participant_tokens):
        """Add participants to a group."""
        return self._call(
            "add_group_participants",
            gateway=gateway,
            group_token=group_token,
            participant_tokens=participant_tokens,
        )

    def remove_group_participants(self, gateway, group_token, participant_tokens):
        """Remove participants from a group."""
        return self._call(
            "remove_group_participants",
            gateway=gateway,
            group_token=group_token,
            participant_tokens=participant_tokens,
        )

    def promote_group_participants(self, gateway, group_token, participant_tokens):
        """Promote participants to admins in a group."""
        return self._call(
            "promote_group_participants",
            gateway=gateway,
            group_token=group_token,
            participant_tokens=participant_tokens,
        )

    def demote_group_participants(self, gateway, group_token, participant_tokens):
        """Demote admins to regular participants in a group."""
        return self._call(
            "demote_group_participants",
            gateway=gateway,
            group_token=group_token,
            participant_tokens=participant_tokens,
        )

    def set_group_subject(self, gateway, group_token, subject):
        """Set the group subject/name."""
        return self._call(
            "set_group_subject",
            gateway=gateway,
            group_token=group_token,
            subject=subject,
        )

    def set_disappearing_timer(self, gateway, token, timer_seconds):
        """Set disappearing message timer for a chat."""
        return self._call(
            "set_disappearing_timer",
            gateway=gateway,
            token=token,
            timer_seconds=timer_seconds,
        )

    def get_business_profile(self, gateway, token):
        """Get business profile info for a contact."""
        return self._call(
            "get_business_profile",
            gateway=gateway,
            token=token,
        )

    def get_privacy_settings(self, gateway):
        """Get privacy settings for the connected account."""
        return self._call(
            "get_privacy_settings",
            gateway=gateway,
        )

    def set_privacy_setting(self, gateway, setting_name, value):
        """Set a privacy setting."""
        return self._call(
            "set_privacy_setting",
            gateway=gateway,
            setting_name=setting_name,
            value=value,
        )

    def reject_call(self, gateway, call_id, from_token):
        """Reject an incoming call."""
        return self._call(
            "reject_call",
            gateway=gateway,
            call_id=call_id,
            from_token=from_token,
        )

    def send_presence(self, gateway, presence):
        """Send presence update (available/unavailable)."""
        return self._call(
            "send_presence",
            gateway=gateway,
            presence=presence,
        )

    def get_profile_picture_info(self, gateway, token):
        """Get profile picture info with options."""
        return self._call(
            "get_profile_picture_info",
            gateway=gateway,
            token=token,
        )

    def ensure_session(self, gateway, fresh=False):
        """Ensure a connected session for the given gateway, starting it if needed.

        This delegates to the underlying WhatsAppWebManager, which has the
        actual implementation.  When the proxy is running locally it will use
        the local manager; when running remotely it will attempt to reconnect.
        """
        kind, target = self._resolve_target()
        if kind == "local":
            return target.ensure_session(gateway, fresh=fresh)
        if kind == "remote":
            # When the owner is in another worker, we need to reconnect locally.
            # Stop any existing session and start a fresh one.
            self.stop_session(gateway.id, logout=False, delete_session=False)
            return target.ensure_session(gateway, fresh=True)
        raise WhatsAppWebError("Could not resolve WhatsApp Web manager target.")

    def fetch_chat_history(self, gateway, channel_token, limit=100, before_id=None):
        """Fetch message history from a WhatsApp chat via RPC."""
        return self._call(
            "fetch_chat_history",
            gateway=gateway,
            channel_token=channel_token,
            limit=limit,
            before_id=before_id,
        )

    def run_manager_method(self, method, gateway, params):
        """Execute a generic manager method via RPC."""
        return self._call(method, gateway=gateway, **params)


_manager = None
_manager_lock = threading.Lock()


def get_manager():
    """Return the process-wide WhatsApp Web manager proxy."""
    global _manager
    if _manager is None:
        with _manager_lock:
            if _manager is None:
                _manager = WhatsAppWebManagerProxy()
    return _manager

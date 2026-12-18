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
from odoo import SUPERUSER_ID, api, tools

NewClient = None
ConnectedEv = None
ConnectFailureEv = None
DisconnectedEv = None
LoggedOutEv = None
MessageEv = None
build_jid = None
_NEONIZE_IMPORT_ERROR = None
_neonize_load_lock = threading.Lock()


def _load_neonize():
    """Import neonize lazily, inside the worker process (never in the master)."""
    global NewClient, ConnectedEv, ConnectFailureEv, DisconnectedEv
    global LoggedOutEv, MessageEv, build_jid, _NEONIZE_IMPORT_ERROR

    if (
        NewClient is not None
        and ConnectedEv is not None
        and build_jid is not None
    ):
        return
    with _neonize_load_lock:
        if (
            NewClient is not None
            and ConnectedEv is not None
            and build_jid is not None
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
    raise WhatsAppWebError(f"Unknown WhatsApp Web operation: {method}")


def jid_to_token(jid):
    """Convert a neonize JID into the token format used by Odoo channels."""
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
        if server in ("c.us", "s.whatsapp.net"):
            server = "s.whatsapp.net"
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
        client = NewClient(session.session_path, new_device=session.new_device)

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

        def on_disconnected(_cli, _event):
            with session.lock:
                if session.state != "unauthenticated":
                    session.state = "disconnected"
                session.qr = None

        def on_logged_out(_cli, _event):
            _logger.info("WhatsApp Web logged out for gateway %s", session.gateway_id)
            self._persist_gateway(
                session,
                whatsapp_web_phone_number=False,
                whatsapp_web_session_data=False,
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
                if event.Info.MessageSource.IsFromMe:
                    return
                self._dispatch_incoming(session, cli, event)
            except Exception:
                _logger.exception(
                    "Failed to process incoming WhatsApp message for gateway %s",
                    session.gateway_id,
                )

        client.event.qr(on_qr)
        client.event(ConnectedEv)(on_connected)
        if ConnectFailureEv is not None:
            client.event(ConnectFailureEv)(on_connect_failure)
        client.event(DisconnectedEv)(on_disconnected)
        client.event(LoggedOutEv)(on_logged_out)
        client.event(MessageEv)(on_message)
        return client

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
        try:
            registry = odoo.modules.registry.Registry(session.dbname)
            with registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                gateway = env["mail.gateway"].sudo().browse(session.gateway_id)
                if gateway.exists():
                    gateway.write(vals)
        except Exception:
            _logger.exception(
                "Failed to persist WhatsApp Web state for gateway %s",
                session.gateway_id,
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
        if not paired:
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
            session = self.ensure_session(gateway)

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

    def send_text(self, gateway, token, body):
        """Send a plain text WhatsApp message."""
        self._require_neonize()
        session = self.ensure_connected_session(gateway)
        jid = token_to_jid(token)
        return session.client.send_message(jid, body)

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
        """Send a media attachment through the connected client."""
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
        payload = {
            "method": method,
            "gateway_id": gateway_id,
            "dbname": dbname,
            "params": params,
        }
        last_error = None
        for _attempt in range(3):
            kind, target = self._resolve_target()
            if kind == "local":
                result = _run_manager_method(
                    target,
                    method,
                    None if method == "stop_session" else gateway,
                    gateway_id,
                    params,
                )
                return self._wrap_result(method, result)
            if kind == "remote":
                try:
                    result = self._remote_call(target, payload, timeout)
                except _OwnerUnavailable as exc:
                    last_error = exc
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

    def stop_session(self, gateway_id, logout=False, delete_session=False):
        return self._call(
            "stop_session",
            gateway_id=gateway_id,
            logout=bool(logout),
            delete_session=bool(delete_session),
        )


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

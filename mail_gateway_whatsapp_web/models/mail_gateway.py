# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging
import secrets

from odoo import api, fields, models
from odoo.exceptions import UserError

from .whatsapp_web_manager import get_manager

_logger = logging.getLogger(__name__)


class MailGateway(models.Model):
    _inherit = "mail.gateway"

    whatsapp_web_session_data = fields.Text(
        string="Session Data",
        help="Persisted session marker for the WhatsApp Web login",
        groups="base.group_system",
    )
    whatsapp_web_phone_number = fields.Char(
        string="Phone Number",
        help="Phone number of the connected WhatsApp account "
        "(read-only after connection)",
        readonly=True,
    )
    whatsapp_web_connected = fields.Boolean(
        string="Connected",
        compute="_compute_whatsapp_web_connected",
        help="Whether the WhatsApp Web account is linked",
    )
    gateway_type = fields.Selection(
        selection_add=[("whatsapp_web", "WhatsApp Web")],
        ondelete={"whatsapp_web": "cascade"},
    )

    @api.depends("whatsapp_web_session_data")
    def _compute_whatsapp_web_connected(self):
        for gateway in self:
            gateway.whatsapp_web_connected = bool(gateway.whatsapp_web_session_data)

    @api.model_create_multi
    def create(self, vals_list):
        """Auto-generate the base gateway token hidden for WhatsApp Web."""
        for vals in vals_list:
            if vals.get("gateway_type") == "whatsapp_web" and not vals.get("token"):
                vals["token"] = secrets.token_urlsafe(24)
        return super().create(vals_list)

    def button_get_qr_code(self):
        """Get a QR code directly from the Python WhatsApp Web client."""
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("This gateway is not a WhatsApp Web gateway."))

        service = self.env["mail.gateway.whatsapp_web"]
        qr, error = service._fetch_qr_code(self)
        if qr:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("QR Code Generated"),
                    "type": "success",
                    "message": self.env._(
                        "Scan the QR code with your WhatsApp mobile app."
                    ),
                    "next": {
                        "type": "ir.actions.act_window",
                        "res_model": "whatsapp.web.qr.wizard",
                        "views": [[False, "form"]],
                        "view_mode": "form",
                        "target": "new",
                        "context": {
                            "default_qr_code": qr,
                            "default_gateway_id": self.id,
                        },
                    },
                },
            }
        raise UserError(
            error or self.env._("Failed to generate QR code. Check the connection.")
        )

    def button_check_connection(self):
        """Check the direct WhatsApp Web connection state."""
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("This gateway is not a WhatsApp Web gateway."))

        service = self.env["mail.gateway.whatsapp_web"]
        state, error = service._fetch_connection_state(self)
        if error:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("WhatsApp Web Connection Error"),
                    "type": "danger",
                    "message": error,
                    "sticky": True,
                },
            }

        if state == "connected":
            info, info_error = service._fetch_service_info(self)
            if info:
                self.write(
                    {
                        "whatsapp_web_phone_number": info.get(
                            "phoneNumber", self.whatsapp_web_phone_number
                        )
                        or self.whatsapp_web_phone_number,
                        "whatsapp_web_session_data": info.get(
                            "sessionData", self.whatsapp_web_session_data
                        )
                        or self.whatsapp_web_session_data,
                    }
                )
            elif info_error:
                _logger.warning("Failed to get phone info: %s", info_error)
        elif state == "unauthenticated":
            get_manager().stop_session(self.id, logout=False, delete_session=True)
            self.write(
                {
                    "whatsapp_web_session_data": False,
                    "whatsapp_web_phone_number": False,
                }
            )

        state_messages = {
            "connected": self.env._("Connected and ready"),
            "connecting": self.env._("Connecting..."),
            "qr": self.env._("Waiting for QR code scan"),
            "disconnected": self.env._("Disconnected"),
            "unauthenticated": self.env._(
                "Session expired, need to scan QR code again"
            ),
        }

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Connection State"),
                "type": "success" if state == "connected" else "warning",
                "message": state_messages.get(state, state),
                "sticky": False,
            },
        }

    def button_disconnect_whatsapp_web(self):
        """Disconnect and remove the local WhatsApp Web session."""
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("This gateway is not a WhatsApp Web gateway."))

        get_manager().stop_session(self.id, logout=True, delete_session=True)
        self.write(
            {
                "whatsapp_web_session_data": False,
                "whatsapp_web_phone_number": False,
            }
        )

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Disconnected"),
                "type": "success",
                "message": self.env._("WhatsApp Web session has been disconnected."),
            },
        }

    def unlink(self):
        manager = get_manager()
        for gateway in self:
            if gateway.gateway_type == "whatsapp_web":
                manager.stop_session(gateway.id, logout=False, delete_session=True)
        return super().unlink()

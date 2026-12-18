# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging

import requests

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class MailGateway(models.Model):
    _inherit = "mail.gateway"

    whatsapp_web_service_url = fields.Char(
        string="WhatsApp Web Service URL",
        help="URL of the Node.js WhatsApp Web service (e.g., http://localhost:3000)",
        default="http://localhost:3000",
    )
    whatsapp_web_service_token = fields.Char(
        string="Service API Token",
        help="API token to authenticate with the WhatsApp Web service",
        groups="base.group_system",
    )
    whatsapp_web_verify_token = fields.Char(
        string="Webhook Verify Token",
        help="Token used to verify incoming webhooks from the service",
        groups="base.group_system",
    )
    whatsapp_web_webhook_secret = fields.Char(
        string="WhatsApp Webhook Secret",
        help="Secret used to sign webhook payloads",
        groups="base.group_system",
    )
    whatsapp_web_session_data = fields.Text(
        string="Session Data",
        help="Encrypted session data to persist WhatsApp Web login",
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
        help="Whether the WhatsApp Web service is connected",
    )
    gateway_type = fields.Selection(
        selection_add=[("whatsapp_web", "WhatsApp Web")],
        ondelete={"whatsapp_web": "cascade"},
    )

    @api.depends("whatsapp_web_session_data")
    def _compute_whatsapp_web_connected(self):
        for gateway in self:
            gateway.whatsapp_web_connected = bool(gateway.whatsapp_web_session_data)

    def button_get_qr_code(self):
        """Get QR code from WhatsApp Web service."""
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("This gateway is not a WhatsApp Web gateway."))

        service = self.env["mail.gateway.whatsapp.web"]
        qr = service._get_qr_code(self)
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
            self.env._("Failed to generate QR code. Check service connection.")
        )

    def button_check_connection(self):
        """Check connection state with WhatsApp Web service."""
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("This gateway is not a WhatsApp Web gateway."))

        service = self.env["mail.gateway.whatsapp.web"]
        state = service._get_connection_state(self)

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
        """Disconnect WhatsApp Web session."""
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("This gateway is not a WhatsApp Web gateway."))

        try:
            response = requests.post(
                f"{self.whatsapp_web_service_url}/api/logout",
                headers={
                    "Authorization": f"Bearer {self.whatsapp_web_service_token}",
                },
                timeout=10,
            )
            response.raise_for_status()
        except Exception as exc:
            _logger.warning("Failed to call logout on service: %s", exc)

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

    def _receive_get_update(self, bot_data, req, **kwargs):
        if self.gateway_type == "whatsapp_web":
            return self.env["mail.gateway.whatsapp.web"]._receive_get_update(
                bot_data, req, **kwargs
            )
        return super()._receive_get_update(bot_data, req, **kwargs)

    def _set_webhook(self, gateway):
        if gateway.gateway_type == "whatsapp_web":
            return gateway.env["mail.gateway.whatsapp.web"]._set_webhook(gateway)
        return super()._set_webhook(gateway)

    def _verify_update(self, bot_data, kwargs):
        if bot_data.get("gateway_type") == "whatsapp_web":
            return self.env["mail.gateway.whatsapp.web"]._verify_update(
                bot_data, kwargs
            )
        return super()._verify_update(bot_data, kwargs)

    def _receive_update(self, gateway, update):
        if gateway.gateway_type == "whatsapp_web":
            return gateway.env["mail.gateway.whatsapp.web"]._receive_update(
                gateway, update
            )
        return super()._receive_update(gateway, update)

    def _send(
        self,
        gateway,
        record,
        auto_commit=False,
        raise_exception=False,
        parse_mode=False,
    ):
        if gateway.gateway_type == "whatsapp_web":
            return gateway.env["mail.gateway.whatsapp.web"]._send(
                gateway, record, auto_commit, raise_exception, parse_mode
            )
        return super()._send(gateway, record, auto_commit, raise_exception, parse_mode)

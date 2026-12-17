# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class WhatsAppWebQRWizard(models.TransientModel):
    _name = "whatsapp.web.qr.wizard"
    _description = "WhatsApp Web QR Code Wizard"

    qr_code = fields.Text("QR Code", readonly=True)
    qr_code_image = fields.Binary("QR Code Image", compute="_compute_qr_code_image")
    gateway_id = fields.Many2one("mail.gateway", readonly=True)
    state = fields.Selection(
        [
            ("waiting", "Waiting for Scan"),
            ("connected", "Connected"),
            ("expired", "Expired"),
        ],
        default="waiting",
        readonly=True,
    )

    @api.depends("qr_code")
    def _compute_qr_code_image(self):
        import base64
        from io import BytesIO

        import qrcode

        for wizard in self:
            if wizard.qr_code:
                qr = qrcode.QRCode(
                    version=1,
                    error_correction=qrcode.constants.ERROR_CORRECT_L,
                    box_size=10,
                    border=4,
                )
                qr.add_data(wizard.qr_code)
                qr.make(fit=True)
                img = qr.make_image(fill_color="black", back_color="white")
                buffer = BytesIO()
                img.save(buffer, format="PNG")
                wizard.qr_code_image = base64.b64encode(buffer.getvalue())
            else:
                wizard.qr_code_image = False

    def action_refresh_qr(self):
        self.ensure_one()
        service = self.env["mail.gateway.whatsapp.web"]
        qr = service._get_qr_code(self.gateway_id)
        if qr:
            self.write({"qr_code": qr, "state": "waiting"})
        return {
            "type": "ir.actions.act_window",
            "res_model": "whatsapp.web.qr.wizard",
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_check_connection(self):
        self.ensure_one()
        service = self.env["mail.gateway.whatsapp.web"]
        state = service._get_connection_state(self.gateway_id)
        if state == "connected":
            self.write({"state": "connected"})
            # Get phone number
            try:
                import requests

                response = requests.get(
                    f"{self.gateway_id.whatsapp_web_service_url}/api/info",
                    headers={
                        "Authorization": (
                            f"Bearer {self.gateway_id.whatsapp_web_service_token}"
                        ),
                    },
                    timeout=10,
                )
                response.raise_for_status()
                info = response.json()
                self.gateway_id.write(
                    {
                        "whatsapp_web_phone_number": info.get("phoneNumber", ""),
                        "whatsapp_web_session_data": info.get("sessionData", ""),
                    }
                )
            except Exception as exc:
                _logger.warning("Failed to get phone info: %s", exc)
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Connected!"),
                    "type": "success",
                    "message": self.env._("WhatsApp Web is now connected."),
                },
            }
        elif state == "unauthenticated":
            self.write({"state": "expired"})
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Session Expired"),
                    "type": "warning",
                    "message": self.env._("Please scan the QR code again."),
                },
            }
        return {
            "type": "ir.actions.act_window",
            "res_model": "whatsapp.web.qr.wizard",
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

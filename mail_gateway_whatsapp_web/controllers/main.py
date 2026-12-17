# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


class WhatsAppWebController(http.Controller):
    @http.route(
        "/mail/gateway/webhook/whatsapp_web/<int:gateway_id>",
        type="json",
        auth="none",
        methods=["POST"],
        csrf=False,
    )
    def whatsapp_web_webhook(self, gateway_id, **kwargs):
        """Handle incoming webhooks from WhatsApp Web service."""
        gateway = request.env["mail.gateway"].sudo().browse(gateway_id)
        if not gateway.exists() or gateway.gateway_type != "whatsapp_web":
            _logger.warning(
                "Webhook received for non-existent or non-WhatsApp Web gateway: %s",
                gateway_id,
            )
            return {"status": "error", "message": "Invalid gateway"}

        # Verify webhook signature
        service = request.env["mail.gateway.whatsapp.web"]
        bot_data = {
            "id": gateway_id,
            "webhook_secret": gateway.whatsapp_web_webhook_secret,
            "gateway_type": "whatsapp_web",
        }
        if not service._verify_update(bot_data, kwargs):
            _logger.warning("Invalid webhook signature for gateway %s", gateway_id)
            return {"status": "error", "message": "Invalid signature"}

        # Process the update
        try:
            service._receive_update(gateway, kwargs)
            return {"status": "ok"}
        except Exception as exc:
            _logger.exception("Error processing WhatsApp Web webhook: %s", exc)
            return {"status": "error", "message": str(exc)}

    @http.route(
        "/mail/gateway/webhook/whatsapp_web/<int:gateway_id>/verify",
        type="http",
        auth="none",
        methods=["GET"],
        csrf=False,
    )
    def whatsapp_web_webhook_verify(self, gateway_id, **kwargs):
        """Handle webhook verification from WhatsApp Web service."""
        gateway = request.env["mail.gateway"].sudo().browse(gateway_id)
        if not gateway.exists() or gateway.gateway_type != "whatsapp_web":
            return request.not_found()

        service = request.env["mail.gateway.whatsapp.web"]
        bot_data = {
            "id": gateway_id,
            "webhook_secret": gateway.whatsapp_web_webhook_secret,
        }
        response = service._receive_get_update(bot_data, request, **kwargs)
        if response:
            return response
        return request.not_found()

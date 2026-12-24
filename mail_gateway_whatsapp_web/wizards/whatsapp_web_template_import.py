# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class WhatsAppWebTemplateImportWizard(models.TransientModel):
    _name = "whatsapp.web.template.import.wizard"
    _description = "Import WhatsApp Web Templates from another Gateway"

    gateway_id = fields.Many2one(
        "mail.gateway",
        string="Destination Gateway",
        required=True,
        readonly=True,
        domain=[("gateway_type", "=", "whatsapp_web")],
    )
    source_gateway_id = fields.Many2one(
        "mail.gateway",
        string="Source Gateway",
        required=True,
        domain="""[
            ('gateway_type', 'in', ('whatsapp', 'whatsapp_web')),
            ('id', '!=', gateway_id)
        ]""",
        help="Gateway de onde os templates serão copiados.",
    )

    @api.model
    def default_get(self, fields_list):
        result = super().default_get(fields_list)
        active_id = self.env.context.get("active_id")
        gateway = self.env["mail.gateway"].browse(active_id)
        if gateway and gateway.gateway_type == "whatsapp_web":
            result["gateway_id"] = gateway.id
        return result

    def action_import(self):
        self.ensure_one()
        source = self.source_gateway_id
        destination = self.gateway_id
        if not source:
            raise UserError(self.env._("Select a source gateway."))
        templates = (
            self.env["mail.whatsapp.template"]
            .sudo()
            .search([("gateway_id", "=", source.id)])
        )
        if not templates:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("No Templates"),
                    "type": "info",
                    "message": self.env._(
                        "The source gateway has no templates to import."
                    ),
                    "sticky": False,
                },
            }
        copied = 0
        for template in templates:
            try:
                template.sudo().copy(
                    {
                        "gateway_id": destination.id,
                        "template_uid": False,
                        "state": "draft",
                    }
                )
                copied += 1
            except Exception as exc:
                _logger.exception(
                    "Failed to copy template %s to gateway %s",
                    template.id,
                    destination.id,
                )
                raise UserError(
                    self.env._(
                        "Could not import template %(name)s: %(error)s",
                        name=template.name,
                        error=exc,
                    )
                ) from exc
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Templates Imported"),
                "type": "success",
                "message": self.env._(
                    "%(copied)d template(s) imported from %(source)s to %(dest)s.",
                    copied=copied,
                    source=source.name,
                    dest=destination.name,
                ),
                "sticky": False,
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

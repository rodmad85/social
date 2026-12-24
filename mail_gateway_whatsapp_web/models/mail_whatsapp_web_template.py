# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import fields, models


class MailWhatsAppTemplate(models.Model):
    _inherit = "mail.whatsapp.template"

    gateway_id = fields.Many2one(
        "mail.gateway",
        domain=[("gateway_type", "in", ("whatsapp", "whatsapp_web"))],
        required=True,
        ondelete="cascade",
        string="Gateway",
    )

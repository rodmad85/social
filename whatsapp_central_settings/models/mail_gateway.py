# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import fields, models


class MailGateway(models.Model):
    _inherit = "mail.gateway"

    is_active = fields.Boolean(
        string="Ativo",
        default=True,
        help="Indica se este gateway está ativo. "
        "Apenas o gateway do tipo selecionado nas Definições permanece ativo.",
    )

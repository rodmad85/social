# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import api, fields, models


class WhatsappComposerInherit(models.TransientModel):
    _inherit = "whatsapp.composer"

    gateway_id = fields.Many2one(
        "mail.gateway",
        domain=[("gateway_type", "in", ("whatsapp", "whatsapp_web"))],
        required=True,
    )

    @api.model
    def default_get(self, fields):
        result = super().default_get(fields)
        gateways = self.env["mail.gateway"].search(
            [("gateway_type", "in", ("whatsapp", "whatsapp_web"))]
        )
        result["find_gateway"] = len(gateways) != 1
        if not result["find_gateway"]:
            result["gateway_id"] = gateways.id
        return result

    @api.depends("res_model", "res_id", "number_field_name", "gateway_id")
    def _compute_is_required_template(self):
        """O template não é obrigatório para o WhatsApp Web (QR Code).

        Templates são um recurso da API Oficial (Meta). Quando o gateway
        selecionado é do tipo whatsapp_web, o campo template deve permanecer
        opcional. Para os demais gateways, mantém a lógica original do pai.
        """
        web_wizards = self.filtered(
            lambda w: w.gateway_id and w.gateway_id.gateway_type == "whatsapp_web"
        )
        for wizard in web_wizards:
            wizard.is_required_template = False

        non_web = self - web_wizards
        if non_web:
            super(WhatsappComposerInherit, non_web)._compute_is_required_template()

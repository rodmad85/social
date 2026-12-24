# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import api, models


class WhatsappComposer(models.TransientModel):
    _inherit = "whatsapp.composer"

    @api.model
    def default_get(self, fields):
        result = super().default_get(fields)
        # Pré-seleciona o gateway de mensagens configurado para o usuário,
        # quando não houver um gateway já definido pelo mecanismo padrão.
        user = self.env.user
        message_gateway = user.wa_message_gateway_id
        if message_gateway and not result.get("gateway_id"):
            result["gateway_id"] = message_gateway.id
        return result

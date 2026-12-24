# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class ResUsers(models.Model):
    _inherit = "res.users"

    wa_message_gateway_id = fields.Many2one(
        "mail.gateway",
        string="Gateway para envio de mensagens",
        domain="[('gateway_type', 'in', ('whatsapp', 'whatsapp_web'))]",
        help="Gateway WhatsApp preferido para envio de mensagens pelo chatter. "
        "Pode ser a API Oficial (Meta) ou o WhatsApp Web (QR Code). "
        "Se não definido, será usado o gateway configurado nas Definições do "
        "WhatsApp Central.",
    )
    wa_call_gateway_id = fields.Many2one(
        "mail.gateway",
        string="Gateway para chamadas",
        domain="[('gateway_type', '=', 'whatsapp')]",
        help="Gateway WhatsApp preferido para efetuar e receber chamadas. "
        "Somente a API Oficial (Meta) suporta chamadas de voz/vídeo. "
        "O WhatsApp Web não suporta chamadas. "
        "Se não definido, será usado o gateway configurado nas Definições do "
        "WhatsApp Central.",
    )

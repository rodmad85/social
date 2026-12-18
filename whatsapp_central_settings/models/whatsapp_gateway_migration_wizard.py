# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.translate import _

WHATSAPP_GATEWAY_TYPES = [
    ("whatsapp", "WhatsApp API Oficial (Meta Business)"),
    ("whatsapp_web", "WhatsApp Web (QR Code)"),
]


class WhatsAppGatewayMigrationWizard(models.TransientModel):
    _name = "whatsapp.gateway.migration.wizard"
    _description = "Wizard de Migração de Gateway WhatsApp"

    channel_id = fields.Many2one(
        "discuss.channel",
        string="Canal",
        required=True,
        readonly=True,
    )
    channel_name = fields.Char(
        related="channel_id.name",
        string="Nome da Conversa",
        readonly=True,
    )
    current_gateway_type = fields.Selection(
        selection=WHATSAPP_GATEWAY_TYPES,
        string="Gateway Atual da Conversa",
        readonly=True,
        help="Gateway no qual a conversa está sendo utilizada atualmente.",
    )
    target_gateway_type = fields.Selection(
        selection=WHATSAPP_GATEWAY_TYPES,
        string="Gateway Configurado",
        readonly=True,
        help="Gateway configurado nas Definições do WhatsApp Central.",
    )
    confirmed = fields.Boolean(
        string="Confirmado",
        default=False,
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        channel_id = self.env.context.get("default_channel_id") or self.env.context.get(
            "channel_id"
        )
        if channel_id:
            channel = self.env["discuss.channel"].browse(channel_id)
            if channel.exists():
                res["channel_id"] = channel.id
                gateway = channel.gateway_id
                res["current_gateway_type"] = (
                    gateway.gateway_type if gateway else False
                )
                # Gateway configurado nas Definições do WhatsApp Central
                settings = self.env["res.config.settings"]
                res["target_gateway_type"] = settings.get_active_gateway_type()
        return res

    def action_confirm_migration(self):
        """Confirma a migração da conversa para o gateway configurado."""
        self.ensure_one()
        if not self.channel_id:
            raise UserError(_("Nenhuma conversa selecionada para migração."))

        target_gateway_type = self.target_gateway_type
        if not target_gateway_type:
            raise UserError(_("Gateway de destino não definido."))

        # Busca o gateway ativo do tipo configurado
        Gateway = self.env["mail.gateway"].sudo()
        target_gateway = Gateway.search(
            [
                ("gateway_type", "=", target_gateway_type),
                ("is_active", "=", True),
            ],
            limit=1,
        )
        if not target_gateway:
            raise UserError(
                _(
                    "Nenhum gateway ativo do tipo '%s' foi encontrado. "
                    "Configure um gateway em Configurações > Técnico > Email > "
                    "Mail Gateways antes de migrar."
                )
                % dict(WHATSAPP_GATEWAY_TYPES).get(target_gateway_type, target_gateway_type)
            )

        channel = self.channel_id

        # Atualiza o gateway do canal
        channel.sudo().write({"gateway_id": target_gateway.id})

        # Atualiza o gateway_type das mensagens do canal
        messages = self.env["mail.message"].sudo().search(
            [
                ("model", "=", "discuss.channel"),
                ("res_id", "=", channel.id),
            ]
        )
        if messages:
            messages.write({"gateway_type": target_gateway_type})

        # Atualiza as notificações gateway do canal
        notifications = self.env["mail.notification"].sudo().search(
            [("gateway_channel_id", "=", channel.id)]
        )
        if notifications:
            notifications.write({"gateway_type": target_gateway_type})

        self.confirmed = True

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Migração concluída"),
                "message": _(
                    "A conversa '%s' agora utilizará o gateway %s."
                )
                % (
                    channel.name,
                    dict(WHATSAPP_GATEWAY_TYPES).get(
                        target_gateway_type, target_gateway_type
                    ),
                ),
                "sticky": False,
                "type": "success",
            },
        }

    def action_cancel(self):
        """Cancela a migração e retorna à conversa."""
        return {"type": "ir.actions.act_window_close"}

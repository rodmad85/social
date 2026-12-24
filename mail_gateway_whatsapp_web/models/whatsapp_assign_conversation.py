# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import api, fields, models


class WhatsAppAssignConversationWizard(models.TransientModel):
    _name = "whatsapp.assign.conversation.wizard.web"
    _description = "Assign WhatsApp Web Conversation"

    user_id = fields.Many2one("res.users", string="Usuário", required=True)
    conversation_ids = fields.Many2many(
        "discuss.channel",
        "whatsapp_assign_conv_web_rel",
        string="Conversas",
    )

    def action_assign(self):
        self.ensure_one()
        for channel in self.conversation_ids:
            if not any(
                m.partner_id == self.user_id.partner_id
                for m in channel.channel_member_ids
            ):
                self.env["discuss.channel.member"].sudo().create(
                    {
                        "partner_id": self.user_id.partner_id.id,
                        "channel_id": channel.id,
                        "is_pinned": False,
                        "unpin_dt": False,
                    }
                )
        return {"type": "ir.actions.act_window_close"}

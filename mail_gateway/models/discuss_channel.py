# Copyright 2024 Dixmit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

import base64
import logging

from odoo import api, fields, models

from odoo.addons.mail.tools.discuss import Store

_logger = logging.getLogger(__name__)


class MailChannel(models.Model):
    _inherit = "discuss.channel"

    gateway_channel_token = fields.Char()
    anonymous_name = fields.Char()  # Same field we will use on im_livechat
    gateway_id = fields.Many2one("mail.gateway")
    gateway_message_ids = fields.One2many(
        "mail.notification",
        inverse_name="gateway_channel_id",
    )
    company_id = fields.Many2one("res.company", default=False)
    channel_type = fields.Selection(
        selection_add=[("gateway", "Gateway")], ondelete={"gateway": "set default"}
    )
    gateway_token = fields.Char(
        related="gateway_id.token",
        string="Gateway related Token",
        required=False,
    )

    def _to_store(self, store: Store):
        result = super()._to_store(store)
        if not self:
            return result
        for record in self:
            store.add(
                record,
                {
                    "gateway": {
                        "id": record.gateway_id.id,
                        "name": record.gateway_id.name,
                        "type": record.gateway_id.gateway_type,
                    },
                    "gateway_name": record.gateway_id.name,
                    "gateway_id": record.gateway_id.id,
                },
            )
        return result

    def _generate_avatar_gateway(self):
        # We will use this function to set a default avatar on each module
        return False

    def _generate_avatar(self):
        if self.channel_type not in ("gateway"):
            return super()._generate_avatar()
        avatar = self._generate_avatar_gateway()
        if not avatar:
            return False
        return base64.b64encode(avatar.encode())

    @api.returns("mail.message", lambda value: value.id)
    def message_post(
        self, *, message_type="notification", gateway_type=False, **kwargs
    ):
        # Suporte a sobrescrita de gateway via composer (seletor de gateway
        # no chatter). Quando ``gateway_id`` é informado nos kwargs, usa esse
        # gateway em vez do gateway do canal para envio da mensagem.
        override_gateway_id = kwargs.pop("gateway_id", False)
        gateway = self.gateway_id
        if override_gateway_id:
            override_gateway = self.env["mail.gateway"].sudo().browse(
                override_gateway_id
            )
            if override_gateway.exists():
                gateway = override_gateway
        message = super().message_post(
            message_type=message_type,
            gateway_type=gateway_type or gateway.gateway_type,
            **kwargs,
        )
        if (
            gateway
            and not self.env.context.get("no_gateway_notification", False)
            and message.message_type != "notification"
        ):
            notif = self.env["mail.notification"].create(
                {
                    "mail_message_id": message.id,
                    "gateway_channel_id": self.id,
                    "notification_type": "gateway",
                    "gateway_type": gateway.gateway_type,
                }
            )
            if override_gateway_id:
                notif = notif.with_context(gateway_id=override_gateway_id)
            notif.send_gateway()
        return message

    def _notify_thread_by_email(self, message, recipients_data, msg_vals=False,
                                **kwargs):
        # Gateway channels (e.g. WhatsApp Web) send messages through the
        # gateway, not by email.  Skip Odoo core's email notification so that
        # recipients without an email address (e.g. a WhatsApp contact like
        # "Jhenyfer") do not trigger "An error occurred while sending an
        # email" failures when a message is posted on the channel.
        if self.channel_type == "gateway":
            return True
        return super()._notify_thread_by_email(
            message, recipients_data, msg_vals=msg_vals, **kwargs
        )

    def _message_update_content(
        self,
        message,
        body,
        attachment_ids=None,
        partner_ids=None,
        strict=True,
        **kwargs,
    ):
        res = super()._message_update_content(
            message=message,
            body=body,
            attachment_ids=attachment_ids,
            partner_ids=partner_ids,
            strict=strict,
            **kwargs,
        )
        if self.channel_type == "gateway" and message.gateway_notification_ids:
            self.env[
                f"mail.gateway.{self.gateway_id.gateway_type}"
            ]._update_content_after_hook(self, message)
            # Sync the edit to WhatsApp via the gateway service.
            gateway = self.gateway_id
            if gateway and gateway.gateway_type == "whatsapp_web":
                for notification in message.gateway_notification_ids:
                    gw_msg_id = notification.gateway_message_id
                    if gw_msg_id:
                        try:
                            self.env[
                                "mail.gateway.whatsapp_web"
                            ]._edit_message(
                                gateway, self, gw_msg_id, body or ""
                            )
                        except Exception as exc:
                            _logger.warning(
                                "Failed to sync message edit to WhatsApp %s: %s",
                                gw_msg_id, exc,
                            )
        return res

    def _message_delete_content(self, message):
        """Called when a message is being deleted from the chatter.

        Sync the deletion to WhatsApp (revoke for everyone) when the message
        belongs to a gateway channel.
        """
        res = super()._message_delete_content(message) if hasattr(
            super(), "_message_delete_content"
        ) else True
        if self.channel_type == "gateway" and message.gateway_notification_ids:
            gateway = self.gateway_id
            if gateway and gateway.gateway_type == "whatsapp_web":
                for notification in message.gateway_notification_ids:
                    gw_msg_id = notification.gateway_message_id
                    if gw_msg_id:
                        try:
                            self.env[
                                "mail.gateway.whatsapp_web"
                            ]._revoke_message(
                                gateway, self, gw_msg_id
                            )
                        except Exception as exc:
                            _logger.warning(
                                "Failed to sync message revoke to WhatsApp %s: %s",
                                gw_msg_id, exc,
                            )
        return res

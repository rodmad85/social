# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from werkzeug.exceptions import NotFound

from odoo import http
from odoo.http import request


class WhatsAppWebMessageReactionController(http.Controller):
    """Controller para adicionar/remover reações em mensagens do WhatsApp Web.

    Segue o mesmo padrão do ``MessageReactionController`` do core mail, mas
    restringido a mensagens enviadas/recebidas pelo gateway WhatsApp Web.
    """

    @http.route(
        "/mail/gateway/whatsapp_web/message/reaction",
        methods=["POST"],
        type="json",
        auth="user",
    )
    def whatsapp_web_message_reaction(self, message_id, content, action, **kwargs):
        """Adiciona ou remove uma reação em uma mensagem do WhatsApp Web.

        :param int message_id: ID da mail.message
        :param str content: Conteúdo da reação (ex: emoji "👍")
        :param str action: "add" para adicionar, "remove" para remover
        """
        message = request.env["mail.message"].sudo().browse(int(message_id))
        if not message.exists():
            raise NotFound()

        # Garantir que a mensagem pertence a um canal de gateway WhatsApp Web.
        notification = (
            request.env["mail.notification"]
            .sudo()
            .search(
                [
                    ("mail_message_id", "=", message.id),
                    ("gateway_type", "=", "whatsapp_web"),
                ],
                limit=1,
            )
        )
        if not notification:
            raise NotFound(
                "A mensagem não pertence a um canal do gateway WhatsApp Web."
            )

        partner = request.env.user.partner_id
        guest = None
        return message._process_message_reaction(content, action, partner, guest)

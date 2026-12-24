# Copyright 2026 Madooit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class WhatsappGroupParticipantWizard(models.TransientModel):
    _name = "whatsapp.group.participant.wizard"
    _description = "WhatsApp Group Participants - Create Partners"

    channel_id = fields.Many2one("discuss.channel", string="Canal", required=True)
    gateway_id = fields.Many2one("mail.gateway", string="Gateway", required=True)
    participant_ids = fields.One2many(
        "whatsapp.group.participant.line",
        "wizard_id",
        string="Participantes",
    )
    state = fields.Selection([
        ("load", "Carregando"),
        ("list", "Lista"),
    ], default="load", string="Estado")
    only_registered = fields.Boolean(
        string="Apenas Cadastrados",
        help="Mostrar apenas participantes que já são parceiros cadastrados no Odoo",
    )
    readonly_view = fields.Boolean(
        string="Modo Somente Leitura",
        help="Não permite criar novos parceiros, apenas visualizar",
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        # Set channel_id and gateway_id from context
        if self.env.context.get("default_channel_id"):
            res["channel_id"] = self.env.context["default_channel_id"]
            channel = self.env["discuss.channel"].browse(
                self.env.context["default_channel_id"]
            )
            if channel.gateway_channel_token and channel.gateway_channel_token.endswith("@g.us"):
                # Set gateway_id from context or from channel
                if self.env.context.get("default_gateway_id"):
                    res["gateway_id"] = self.env.context["default_gateway_id"]
                elif channel.gateway_id:
                    res["gateway_id"] = channel.gateway_id.id
                # Set flags from context
                if self.env.context.get("default_only_registered"):
                    res["only_registered"] = True
                if self.env.context.get("default_readonly_view"):
                    res["readonly_view"] = True
                # When readonly_view (Client button), auto-load participants
                if res.get("readonly_view"):
                    res["state"] = "list"
                    try:
                        gateway = self.env["mail.gateway"].browse(res["gateway_id"])
                        group_token = channel.gateway_channel_token
                        participants = self.env["mail.gateway.whatsapp_web"].get_group_participants(
                            gateway, group_token
                        )
                        # Only show registered contacts
                        lines = []
                        for p in participants:
                            # Busca pelo telefone ou jid
                            search_id = p.get("phone") or p.get("jid") or ""
                            partner = self.env["mail.gateway.whatsapp_web"]._whatsapp_find_partner(
                                search_id
                            )
                            if not partner:
                                continue
                            lines.append((0, 0, {
                                "wizard_id": 0,  # Will be set on create
                                "jid": p.get("jid") or p.get("phone") or "",
                                "name": p.get("name") or "",
                                "phone": p.get("phone") or "",
                                "is_admin": p.get("is_admin", False),
                                "is_super_admin": p.get("is_super_admin", False),
                                "partner_id": partner.id if partner else False,
                                "is_registered": bool(partner),
                            }))
                        res["participant_ids"] = lines
                    except Exception as exc:
                        _logger.exception("Erro ao carregar participantes automáticomente")
        return res

    def action_load_participants(self):
        """Carregar participantes do grupo via WhatsApp Web API."""
        self.ensure_one()

        if not self.channel_id.gateway_channel_token:
            raise UserError(_("Canal não tem token do WhatsApp."))

        if not self.channel_id.gateway_channel_token.endswith("@g.us"):
            raise UserError(_("Este canal não é um grupo do WhatsApp."))

        if not self.gateway_id:
            raise UserError(_("Gateway não configurado para este canal."))

        # Chamar o método do gateway para buscar participantes
        gateway = self.gateway_id
        group_token = self.channel_id.gateway_channel_token

        _logger.info(
            "Buscando participantes do grupo %s via gateway %s",
            group_token,
            gateway.id,
        )

        try:
            # Usar o manager do whatsapp_web para buscar participantes
            participants = self.env["mail.gateway.whatsapp_web"].get_group_participants(
                gateway, group_token
            )
        except UserError:
            raise
        except Exception as exc:
            _logger.exception("Erro ao buscar participantes do grupo %s", group_token)
            raise UserError(_("Erro inesperado ao buscar participantes: %s") % exc)

        _logger.info("Encontrados %d participantes", len(participants))

        # Limpar linhas existentes
        self.participant_ids.unlink()

        # Criar linhas para cada participante
        lines = []
        for p in participants:
            # Verificar se já existe parceiro cadastrado (busca pelo telefone ou jid)
            search_id = p.get("phone") or p.get("jid") or ""
            partner = self.env["mail.gateway.whatsapp_web"]._whatsapp_find_partner(
                search_id
            )
            # Se only_registered, pular participantes não cadastrados
            if self.only_registered and not partner:
                continue
            lines.append((0, 0, {
                "wizard_id": self.id,
                "jid": p.get("jid") or p.get("phone") or "",
                "name": p.get("name") or "",
                "phone": p.get("phone") or "",
                "is_admin": p.get("is_admin", False),
                "is_super_admin": p.get("is_super_admin", False),
                "partner_id": partner.id if partner else False,
                "is_registered": bool(partner),
            }))
        
        self.participant_ids = lines
        self.state = "list"
        
        if not participants:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Aviso"),
                    "message": _("Nenhum participante encontrado. Verifique se o gateway está conectado."),
                    "type": "warning",
                },
            }

        if self.only_registered and not lines:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Aviso"),
                    "message": _("Nenhum participante do grupo é um contato cadastrado no Odoo."),
                    "type": "warning",
                },
            }

        return {
            "type": "ir.actions.act_window",
            "res_model": "whatsapp.group.participant.wizard",
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_create_partners(self):
        """Criar parceiros para os participantes selecionados."""
        self.ensure_one()
        created = 0
        for line in self.participant_ids.filtered(lambda l: l.create_partner and not l.partner_id):
            partner = self.env["res.partner"].create({
                "name": line.name or line.phone,
                "phone": line.phone,
            })
            # Criar link do gateway
            self.env["res.partner.gateway.channel"].create({
                "partner_id": partner.id,
                "gateway_id": self.gateway_id.id,
                "gateway_token": line.jid,
            })
            line.partner_id = partner.id
            line.is_registered = True
            created += 1

        if created:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Sucesso"),
                    "message": _("Criados %d parceiros.") % created,
                    "type": "success",
                },
            }
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Aviso"),
                "message": _("Nenhum parceiro criado."),
                "type": "warning",
            },
        }


class WhatsappGroupParticipantLine(models.TransientModel):
    _name = "whatsapp.group.participant.line"
    _description = "WhatsApp Group Participant Line"

    wizard_id = fields.Many2one(
        "whatsapp.group.participant.wizard",
        string="Wizard",
        required=True,
        ondelete="cascade",
    )
    jid = fields.Char(string="JID", required=True)
    name = fields.Char(string="Nome")
    phone = fields.Char(string="Telefone")
    is_admin = fields.Boolean(string="Admin")
    is_super_admin = fields.Boolean(string="Super Admin")
    partner_id = fields.Many2one("res.partner", string="Parceiro Cadastrado")
    is_registered = fields.Boolean(string="Já Cadastrado")
    create_partner = fields.Boolean(string="Criar Parceiro", default=False)
    readonly_view = fields.Boolean(
        string="Modo Somente Leitura",
        related="wizard_id.readonly_view",
        store=False,
        readonly=True,
    )

    @api.onchange("create_partner")
    def _onchange_create_partner(self):
        if self.create_partner and self.is_registered:
            self.create_partner = False
            return {
                "warning": {
                    "title": _("Aviso"),
                    "message": _("Este participante já é um parceiro cadastrado."),
                }
            }

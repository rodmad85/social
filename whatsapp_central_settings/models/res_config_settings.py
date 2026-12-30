# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

import logging

from odoo import Command, api, fields, models
from odoo.tools.translate import _

_logger = logging.getLogger(__name__)

PARAM_PREFIX = "whatsapp_central_settings."

MODULE_CALLING = "odoo_whatsapp_calling"
MODULE_BASE = "tus_meta_whatsapp_base"
MODULE_WHATSAPP_WEB = "mail_gateway_whatsapp_web"
MENU_CALLING_CONVERSATIONS = (
    "mail_gateway_whatsapp_messages.menu_mail_whatsapp_conversations"
)

WHATSAPP_GATEWAY_TYPES = [
    ("whatsapp", "WhatsApp API Oficial (Meta Business)"),
    ("whatsapp_web", "WhatsApp Web (QR Code)"),
]


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    # 0. Seleção do Gateway WhatsApp
    wa_gateway_type = fields.Selection(
        selection=WHATSAPP_GATEWAY_TYPES,
        string="Gateway WhatsApp",
        default="whatsapp",
        config_parameter=PARAM_PREFIX + "wa_gateway_type",
        help="Selecione qual gateway WhatsApp será utilizado:\n"
        "- WhatsApp API Oficial (Meta Business): usa a API oficial da Meta "
        "via módulo mail_gateway_whatsapp\n"
        "- WhatsApp Web (QR Code): conecta via WhatsApp Web escaneando QR Code "
        "via módulo mail_gateway_whatsapp_web",
    )

    # 1. Recebimento de ligações — quem deverá receber.
    # Mapeia para provider.wa_call_responsible_user_ids quando o módulo de
    # chamada estiver instalado.
    wa_call_receive_user_ids = fields.Many2many(
        "res.users",
        relation="res_config_settings_wa_call_receive_user_rel",
        column1="config_id",
        column2="user_id",
        string="Recebimento de ligações — quem deverá receber",
        help="Usuários responsáveis por receber ligações do WhatsApp. "
        "Sincronizado com provider.wa_call_responsible_user_ids quando o módulo "
        "odoo_whatsapp_calling estiver instalado.",
    )

    # 2. Efetuar ligações — quem pode efetuar.
    wa_call_make_user_ids = fields.Many2many(
        "res.users",
        relation="res_config_settings_wa_call_make_user_rel",
        column1="config_id",
        column2="user_id",
        string="Efetuar ligações — quem pode efetuar",
        help="Usuários autorizados a efetuar ligações via WhatsApp.",
    )

    # 2.1 Allowed Providers — res.users.provider_ids (tus_meta_whatsapp_base).
    # Obrigatório para que a ligação funcione: sem ele o wizard de composição
    # não encontra o provider padrão do usuário.
    wa_call_provider_user_ids = fields.Many2many(
        "res.users",
        relation="res_config_settings_wa_call_provider_user_rel",
        column1="config_id",
        column2="user_id",
        string="Allowed Providers — quem terá os provedores liberados",
        help="Usuários que terão o campo Allowed Providers "
        "(res.users.provider_ids) preenchido com os provedores da empresa. "
        "Sem esse campo as ligações não são iniciadas.",
    )

    # 2.2 Default Provider — res.users.provider_id (tus_meta_whatsapp_base).
    # Sem ele o botão de ligação não faz nada (guarda silenciosa em
    # res.partner.initiate_call_on_whatsapp).
    wa_call_default_provider_user_ids = fields.Many2many(
        "res.users",
        relation="res_config_settings_wa_call_default_provider_rel",
        column1="config_id",
        column2="user_id",
        string="Default Provider — quem terá o provedor padrão definido",
        help="Usuários que terão o campo Default Provider "
        "(res.users.provider_id) definido com o provedor da empresa. Sem esse "
        "campo o botão de ligação não executa nenhuma ação.",
    )

    # 3. Editar configurações de mensagens template — quem pode editar.
    wa_template_edit_user_ids = fields.Many2many(
        "res.users",
        relation="res_config_settings_wa_template_edit_user_rel",
        column1="config_id",
        column2="user_id",
        string="Editar templates de mensagem — quem pode editar",
        help="Usuários autorizados a criar/editar mensagens template do WhatsApp.",
    )

    # 4. Mensagens não atribuídas.
    wa_unassigned_action = fields.Selection(
        [
            ("list", "Ir para a lista de mensagens"),
            ("assign", "Atribuir diretamente a um usuário"),
        ],
        string="Mensagens não atribuídas",
        default="list",
        help="Define se as mensagens WhatsApp não atribuídas vão para a lista de "
        "mensagens ou são atribuídas diretamente a um usuário.",
    )
    wa_unassigned_user_id = fields.Many2one(
        "res.users",
        string="Usuário padrão para atribuição",
        help="Usuário ao qual as mensagens não atribuídas serão atribuídas "
        "diretamente, quando a opção acima for 'Atribuir diretamente a um "
        "usuário'.",
    )

    # 5. Quem pode ver o menu WhatsApp - Conversas no módulo Mensagens (Discuss).
    wa_conversation_menu_group_ids = fields.Many2many(
        "res.groups",
        string="Quem pode ver o menu WhatsApp - Conversas",
        help="Grupos de usuários autorizados a ver o menu WhatsApp - Conversas "
        "no módulo Mensagens (Discuss).",
    )

    # -------------------------------------------------------------------------
    # Ações para visualizar gateways e usuários (configuração mista)
    # -------------------------------------------------------------------------

    def action_view_official_users(self):
        """Abre a lista de usuários que têm gateway API Oficial configurado."""
        self.ensure_one()
        official_gateway_ids = self.env["mail.gateway"].sudo().search(
            [("gateway_type", "=", "whatsapp")]
        ).ids
        return {
            "type": "ir.actions.act_window",
            "name": "Usuários com Gateway API Oficial",
            "res_model": "res.users",
            "view_mode": "list,form",
            "domain": [("wa_message_gateway_id", "in", official_gateway_ids)],
            "context": {"default_wa_message_gateway_id": False},
            "target": "current",
        }

    def action_view_web_users(self):
        """Abre a lista de usuários que têm gateway WhatsApp Web configurado."""
        self.ensure_one()
        web_gateway_ids = self.env["mail.gateway"].sudo().search(
            [("gateway_type", "=", "whatsapp_web")]
        ).ids
        return {
            "type": "ir.actions.act_window",
            "name": "Usuários com Gateway WhatsApp Web",
            "res_model": "res.users",
            "view_mode": "list,form",
            "domain": [("wa_message_gateway_id", "in", web_gateway_ids)],
            "context": {"default_wa_message_gateway_id": False},
            "target": "current",
        }

    # -------------------------------------------------------------------------
    # get_values / set_values
    # -------------------------------------------------------------------------

    @api.model
    def get_values(self):
        res = super().get_values()
        ICPSudo = self.env["ir.config_parameter"].sudo()

        def _ids(param_name):
            # x2many fields must be returned as a list of commands (not as a
            # plain list of ids). ``res.config.settings.default_get`` feeds
            # these values into the ``onchange`` machinery, which serializes
            # x2many values as commands; returning bare ints raises
            # "TypeError: 'int' object is not subscriptable".
            raw = ICPSudo.get_param(PARAM_PREFIX + param_name) or ""
            ids = [int(x) for x in raw.split(",") if x.strip()]
            return [Command.set(ids)] if ids else False

        res.update(
            wa_gateway_type=ICPSudo.get_param(PARAM_PREFIX + "wa_gateway_type")
            or "whatsapp",
            wa_call_receive_user_ids=_ids("wa_call_receive_user_ids"),
            wa_call_make_user_ids=_ids("wa_call_make_user_ids"),
            wa_template_edit_user_ids=_ids("wa_template_edit_user_ids"),
            wa_call_provider_user_ids=_ids("wa_call_provider_user_ids"),
            wa_call_default_provider_user_ids=_ids("wa_call_default_provider_user_ids"),
            wa_unassigned_action=(
                ICPSudo.get_param(PARAM_PREFIX + "wa_unassigned_action") or "list"
            ),
            wa_unassigned_user_id=(
                int(ICPSudo.get_param(PARAM_PREFIX + "wa_unassigned_user_id"))
                if ICPSudo.get_param(PARAM_PREFIX + "wa_unassigned_user_id")
                else False
            ),
            wa_conversation_menu_group_ids=_ids("wa_conversation_menu_group_ids"),
        )
        return res

    def set_values(self):
        res = super().set_values()
        ICPSudo = self.env["ir.config_parameter"].sudo()

        def _store(field_name):
            ids = [str(rec.id) for rec in self[field_name]]
            ICPSudo.set_param(PARAM_PREFIX + field_name, ",".join(ids) if ids else "")

        _store("wa_call_receive_user_ids")
        _store("wa_call_make_user_ids")
        _store("wa_template_edit_user_ids")
        _store("wa_conversation_menu_group_ids")
        _store("wa_call_provider_user_ids")
        _store("wa_call_default_provider_user_ids")

        self._sync_call_provider_fields()

        ICPSudo.set_param(
            PARAM_PREFIX + "wa_unassigned_action",
            self.wa_unassigned_action or "list",
        )
        ICPSudo.set_param(
            PARAM_PREFIX + "wa_unassigned_user_id",
            str(self.wa_unassigned_user_id.id) if self.wa_unassigned_user_id else "",
        )

        # Aplica a visibilidade do menu WhatsApp - Conversas quando houver
        # grupos selecionados.
        menu = self.env.ref(MENU_CALLING_CONVERSATIONS, raise_if_not_found=False)
        if menu and self.wa_conversation_menu_group_ids:
            menu.sudo().write(
                {"groups_id": [(6, 0, self.wa_conversation_menu_group_ids.ids)]}
            )

        # Adapta configurações baseadas no gateway selecionado
        self._adapt_gateway_settings()
        return res

    def _adapt_gateway_settings(self):
        """Adapta configurações específicas quando o gateway WhatsApp é alterado."""
        gateway_type = self.wa_gateway_type

        if gateway_type == "whatsapp_web":
            self._adapt_for_whatsapp_web()
        elif gateway_type == "whatsapp":
            self._adapt_for_whatsapp_official()

    def _adapt_for_whatsapp_web(self):
        """Configurações específicas para WhatsApp Web (QR Code)."""
        # Verifica se o módulo mail_gateway_whatsapp_web está instalado
        if not self._module_installed(MODULE_WHATSAPP_WEB):
            _logger.warning(
                "Módulo %s não instalado. Instale-o para usar WhatsApp Web.",
                MODULE_WHATSAPP_WEB,
            )
            return

        # Desabilita configurações de calling (só funcionam com API oficial)
        # As ligações WhatsApp não funcionam com WhatsApp Web
        _logger.info(
            "Gateway WhatsApp Web selecionado: chamadas de voz/vídeo desabilitadas. "
            "Use a API Oficial (Meta) para chamadas."
        )

        # Sincroniza o gateway ativo para whatsapp_web
        self._sync_active_gateway("whatsapp_web")

        # Configura webhook padrão se não configurado
        self._ensure_whatsapp_web_webhook()

    def _adapt_for_whatsapp_official(self):
        """Configurações específicas para WhatsApp API Oficial (Meta)."""
        # Reabilita configurações de calling
        if self.wa_call_receive_user_ids and self._module_installed(MODULE_CALLING):
            try:
                Provider = self.env["provider"].sudo()
                providers = Provider.search([])
                for provider in providers:
                    provider.write(
                        {
                            "wa_call_responsible_user_ids": [
                                (6, 0, self.wa_call_receive_user_ids.ids)
                            ]
                        }
                    )
            except Exception:
                _logger.warning(
                    "Modelo 'provider' indisponível: o módulo %s não está "
                    "instalado.",
                    MODULE_CALLING,
                )

        # Sincroniza o gateway ativo para whatsapp
        self._sync_active_gateway("whatsapp")

        # Sincroniza providers para calling
        self._sync_call_provider_fields()

    def _sync_active_gateway(self, gateway_type):
        """Define o gateway ativo baseado no tipo selecionado."""
        # Desativa todos os gateways do tipo whatsapp
        Gateways = self.env["mail.gateway"].sudo()
        whatsapp_gateways = Gateways.search(
            [("gateway_type", "in", ["whatsapp", "whatsapp_web"])]
        )
        whatsapp_gateways.write({"is_active": False})

        # Ativa o primeiro gateway do tipo selecionado (ou cria se não existir)
        target_gateway = Gateways.search([("gateway_type", "=", gateway_type)], limit=1)

        if target_gateway:
            target_gateway.write({"is_active": True})
            _logger.info("Gateway %s ativado: %s", gateway_type, target_gateway.name)
        else:
            _logger.warning(
                "Nenhum gateway do tipo %s encontrado. Crie um em Configurações > "
                "Técnico > Email > Mail Gateways.",
                gateway_type,
            )

    def _ensure_whatsapp_web_webhook(self):
        """Garante que o webhook do WhatsApp Web está configurado."""
        if not self._module_installed(MODULE_WHATSAPP_WEB):
            return

        Gateway = self.env["mail.gateway"].sudo()
        web_gateway = Gateway.search([("gateway_type", "=", "whatsapp_web")], limit=1)

        if not web_gateway:
            return

        # Verifica se o webhook está integrado
        if web_gateway.integrated_webhook_state != "integrated":
            _logger.info(
                "Webhook do WhatsApp Web não integrado. Configure o webhook no "
                "serviço Node.js apontando para: /mail/gateway/webhook/whatsapp_web/%s",
                web_gateway.id,
            )

    def _module_installed(self, module_name):
        return bool(
            self.env["ir.module.module"].search(
                [("name", "=", module_name), ("state", "=", "installed")], limit=1
            )
        )

    def _sync_call_provider_fields(self):
        """Aplica Allowed Providers e Default Provider nos usuários.

        Campos ``res.users.provider_ids`` e ``res.users.provider_id`` vindos do
        módulo ``tus_meta_whatsapp_base``. São obrigatórios para que as
        ligações funcionem:

        * ``provider_id`` vazio faz com que o botão de ligação não faça nada
          (``initiate_call_on_whatsapp`` retorna ``None`` silenciosamente);
        * ``provider_ids`` vazio impede o wizard ``wa.compose.message`` de
          resolver o provider padrão do usuário.
        """
        Users = self.env["res.users"]
        if "provider_id" not in Users._fields or "provider_ids" not in Users._fields:
            _logger.warning(
                "Campos provider_id/provider_ids indisponíveis em res.users: "
                "instale o módulo %s para habilitar Allowed/Default Provider.",
                MODULE_BASE,
            )
            return

        Provider = self.env["provider"].sudo()
        all_providers = Provider.search([])

        # Allowed Providers: adiciona os provedores às empresas do usuário,
        # preservando vínculos já existentes de outras empresas.
        for user in self.wa_call_provider_user_ids.sudo():
            providers = self._providers_for_user(user, all_providers)
            if not providers:
                continue
            merged = user.provider_ids | providers
            if merged != user.provider_ids:
                user.write({"provider_ids": [Command.set(merged.ids)]})

        # Default Provider: apenas preenche quando vazio, para não sobrescrever
        # uma escolha explícita do usuário/administrador.
        for user in self.wa_call_default_provider_user_ids.sudo():
            if user.provider_id:
                continue
            providers = self._providers_for_user(user, all_providers)
            if providers:
                user.write({"provider_id": providers[0].id})

    @api.model
    def _providers_for_user(self, user, all_providers):
        """Retorna os provedores compatíveis com as empresas do usuário."""
        companies = user.company_ids or self.env.company
        return all_providers.filtered(lambda p: p.company_id in companies)

    # -------------------------------------------------------------------------
    # Métodos públicos para uso em outros módulos
    # -------------------------------------------------------------------------

    @api.model
    def get_active_gateway_type(self):
        """Retorna o tipo de gateway WhatsApp ativo configurado."""
        ICPSudo = self.env["ir.config_parameter"].sudo()
        return ICPSudo.get_param(PARAM_PREFIX + "wa_gateway_type") or "whatsapp"

    @api.model
    def is_whatsapp_web_active(self):
        """Verifica se o WhatsApp Web está ativo."""
        return self.get_active_gateway_type() == "whatsapp_web"

    @api.model
    def is_whatsapp_official_active(self):
        """Verifica se a API Oficial do WhatsApp está ativa."""
        return self.get_active_gateway_type() == "whatsapp"

    @api.model
    def get_active_gateway(self):
        """Retorna o gateway ativo configurado."""
        gateway_type = self.get_active_gateway_type()
        return (
            self.env["mail.gateway"]
            .sudo()
            .search(
                [("gateway_type", "=", gateway_type), ("is_active", "=", True)], limit=1
            )
        )

    # -------------------------------------------------------------------------
    # Migração de gateway de conversas WhatsApp
    # -------------------------------------------------------------------------

    @api.model
    def check_conversation_gateway_migration(self, channel_id):
        """Verifica se uma conversa do WhatsApp precisa ser migrada para o
        gateway configurado nas Definições do WhatsApp Central.

        Retorna um dicionário com:
          * ``need_migration``: booleano indicando se há desalinhamento;
          * ``current_gateway_type``: tipo do gateway atual da conversa;
          * ``target_gateway_type``: tipo do gateway configurado;
          * ``wizard_action``: ação para abrir o wizard de confirmação (apenas
            quando ``need_migration`` for True).
        """
        channel = self.env["discuss.channel"].browse(channel_id)
        if not channel.exists():
            return {"need_migration": False}

        gateway = channel.gateway_id
        current_gateway_type = gateway.gateway_type if gateway else False
        target_gateway_type = self.get_active_gateway_type()

        # Só considera conversas do WhatsApp (qualquer um dos dois gateways)
        if current_gateway_type not in ("whatsapp", "whatsapp_web"):
            return {"need_migration": False}

        need_migration = current_gateway_type != target_gateway_type

        result = {
            "need_migration": need_migration,
            "current_gateway_type": current_gateway_type,
            "target_gateway_type": target_gateway_type,
        }

        if need_migration:
            view = self.env.ref(
                "whatsapp_central_settings.view_whatsapp_gateway_migration_wizard_form",
                raise_if_not_found=False,
            )
            result["wizard_action"] = {
                "type": "ir.actions.act_window",
                "name": _("Migração de Gateway WhatsApp"),
                "res_model": "whatsapp.gateway.migration.wizard",
                "view_mode": "form",
                "views": [[view.id, "form"]] if view else [[False, "form"]],
                "target": "new",
                "context": {
                    "default_channel_id": channel.id,
                },
            }

        return result

    @api.model
    def migrate_conversation_gateway(self, channel_id, target_gateway_type):
        """Realiza a migração de uma conversa do WhatsApp para outro gateway.

        Atualiza o gateway do canal, o gateway_type das mensagens e das
        notificações gateway vinculadas ao canal.
        """
        channel = self.env["discuss.channel"].browse(channel_id)
        if not channel.exists():
            return False

        Gateway = self.env["mail.gateway"].sudo()
        target_gateway = Gateway.search(
            [
                ("gateway_type", "=", target_gateway_type),
                ("is_active", "=", True),
            ],
            limit=1,
        )
        if not target_gateway:
            return False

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

        return True

    @api.model
    def get_available_whatsapp_gateways(self):
        """Retorna a lista de gateways WhatsApp disponíveis para o combobox."""
        Gateway = self.env["mail.gateway"].sudo()
        gateways = Gateway.search(
            [("gateway_type", "in", ["whatsapp", "whatsapp_web"])]
        )
        return [
            {
                "id": g.id,
                "name": g.name,
                "gateway_type": g.gateway_type,
                "is_active": g.is_active,
            }
            for g in gateways
        ]

    @api.model
    def get_whatsapp_web_gateways_with_users(self):
        """Retorna os gateways WhatsApp Web com os usuários configurados para cada um.

        Retorna uma lista de dicionários com:
          * id, name, phone_number, connected, is_active: dados do gateway
          * users: lista de usuários que têm este gateway como
            ``wa_message_gateway_id`` (id, name, login, email)
        """
        Gateways = self.env["mail.gateway"].sudo()
        Users = self.env["res.users"].sudo()
        gateways = Gateways.search([("gateway_type", "=", "whatsapp_web")])
        result = []
        for gateway in gateways:
            users = Users.search(
                [("wa_message_gateway_id", "=", gateway.id)]
            )
            result.append(
                {
                    "id": gateway.id,
                    "name": gateway.name,
                    "phone_number": gateway.whatsapp_web_phone_number or "",
                    "connected": bool(gateway.whatsapp_web_connected),
                    "is_active": gateway.is_active,
                    "users": [
                        {
                            "id": u.id,
                            "name": u.name,
                            "login": u.login,
                            "email": u.email or "",
                        }
                        for u in users
                    ],
                }
            )
        return result

    @api.model
    def get_user_gateway_config(self, user=None):
        """Retorna a configuração de gateway do usuário (direção reversa).

        Usado nas definições de usuário para mostrar qual gateway está
        configurado para envio de mensagens e para chamadas.

        :param user: registro de res.users (default: usuário atual)
        :return: dicionário com message_gateway e call_gateway
        """
        user = user or self.env.user
        message_gateway = user.wa_message_gateway_id
        call_gateway = user.wa_call_gateway_id
        return {
            "user_id": user.id,
            "user_name": user.name,
            "message_gateway": {
                "id": message_gateway.id,
                "name": message_gateway.name,
                "gateway_type": message_gateway.gateway_type,
            }
            if message_gateway
            else None,
            "call_gateway": {
                "id": call_gateway.id,
                "name": call_gateway.name,
                "gateway_type": call_gateway.gateway_type,
            }
            if call_gateway
            else None,
        }

    @api.model
    def get_user_available_gateways(self, exclude_gateway_id=None):
        """Retorna os gateways WhatsApp disponíveis para o usuário atual.

        :param exclude_gateway_id: ID do gateway a excluir (ex: o usado na
            conversa atual)
        :return: lista de dicionários {id, name, gateway_type}
        """
        Gateway = self.env["mail.gateway"].sudo()
        domain = [("gateway_type", "in", ("whatsapp", "whatsapp_web"))]
        gateways = Gateway.search(domain)
        result = []
        for g in gateways:
            if exclude_gateway_id and g.id == exclude_gateway_id:
                continue
            result.append(
                {
                    "id": g.id,
                    "name": g.name,
                    "gateway_type": g.gateway_type,
                    "is_active": g.is_active,
                }
            )
        return result

    # -------------------------------------------------------------------------
    # Gateway por usuário
    # -------------------------------------------------------------------------

    @api.model
    def get_user_message_gateway(self, user=None):
        """Retorna o gateway de envio de mensagens do usuário.

        Se o usuário tiver um gateway configurado em
        ``res.users.wa_message_gateway_id``, retorna esse gateway.
        Caso contrário, retorna o gateway ativo configurado nas Definições
        do WhatsApp Central (configuração global).

        :param user: registro de ``res.users`` (default: usuário atual)
        :return: registro de ``mail.gateway`` ou ``False``
        """
        user = user or self.env.user
        if user.wa_message_gateway_id:
            return user.wa_message_gateway_id
        return self.get_active_gateway()

    @api.model
    def get_user_call_gateway(self, user=None):
        """Retorna o gateway de chamadas do usuário.

        Se o usuário tiver um gateway configurado em
        ``res.users.wa_call_gateway_id``, retorna esse gateway.
        Caso contrário, retorna o gateway ativo configurado nas Definições
        do WhatsApp Central (configuração global).

        Apenas gateways do tipo ``whatsapp`` (API Oficial) suportam chamadas.

        :param user: registro de ``res.users`` (default: usuário atual)
        :return: registro de ``mail.gateway`` ou ``False``
        """
        user = user or self.env.user
        if user.wa_call_gateway_id:
            return user.wa_call_gateway_id
        return self.get_active_gateway()

    @api.model
    def change_message_gateway(self, message_id, target_gateway_type):
        """Altera o gateway_type de uma mensagem individual."""
        message = self.env["mail.message"].browse(message_id)
        if not message.exists():
            return False

        Gateway = self.env["mail.gateway"].sudo()
        target_gateway = Gateway.search(
            [
                ("gateway_type", "=", target_gateway_type),
                ("is_active", "=", True),
            ],
            limit=1,
        )
        if not target_gateway:
            return False

        message.sudo().write({"gateway_type": target_gateway_type})

        # Também atualiza o gateway_id do canal se for uma mensagem de canal
        if message.model == "discuss.channel" and message.res_id:
            channel = self.env["discuss.channel"].browse(message.res_id)
            if channel.exists():
                channel.sudo().write({"gateway_id": target_gateway.id})

        return True

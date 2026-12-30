# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging
import secrets

from odoo import api, Command, fields, models
from odoo.exceptions import UserError

from .whatsapp_web_manager import get_manager

_logger = logging.getLogger(__name__)


class MailGateway(models.Model):
    _inherit = "mail.gateway"

    whatsapp_web_session_data = fields.Text(
        string="Session Data",
        help="Persisted session marker for the WhatsApp Web login",
        groups="base.group_system",
    )
    whatsapp_web_phone_number = fields.Char(
        string="Phone Number",
        help="Phone number of the connected WhatsApp account "
        "(read-only after connection)",
        readonly=True,
    )
    whatsapp_web_connected = fields.Boolean(
        string="Connected",
        compute="_compute_whatsapp_web_connected",
        help="Whether the WhatsApp Web account is linked",
    )
    whatsapp_web_initial_sync_done = fields.Boolean(
        string="Initial Sync Done",
        help="Whether the initial sync of contacts and messages has been completed",
        default=False,
        readonly=True,
    )
    gateway_type = fields.Selection(
        selection_add=[("whatsapp_web", "WhatsApp Web")],
        ondelete={"whatsapp_web": "cascade"},
    )
    unassigned_channel_id = fields.Many2one(
        "discuss.channel",
        string="Canal Não Atribuído",
        domain=[("channel_type", "=", "gateway")],
        help="[DEPRECATED] Mantido apenas para compatibilidade. "
        "Mensagens de contatos não cadastrados agora criam canais individuais "
        "por contato automaticamente. Este campo não é mais usado para roteamento.",
    )
    whatsapp_web_template_ids = fields.One2many(
        "mail.whatsapp.template",
        "gateway_id",
        domain=[("gateway_id.gateway_type", "=", "whatsapp_web")],
        string="WhatsApp Web Templates",
    )
    whatsapp_web_template_count = fields.Integer(
        compute="_compute_whatsapp_web_template_count",
        string="Template Count",
    )
    whatsapp_web_push_name = fields.Char(
        string="Nome Push (Exibição)",
        help="Nome de exibição (push name) usado quando este gateway envia "
        "mensagens pelo WhatsApp Web. Se vazio, usa o nome do próprio número "
        "conectado no WhatsApp.",
    )

    @api.depends("whatsapp_web_session_data")
    def _compute_whatsapp_web_connected(self):
        for gateway in self:
            gateway.whatsapp_web_connected = bool(gateway.whatsapp_web_session_data)

    @api.depends("whatsapp_web_template_ids")
    def _compute_whatsapp_web_template_count(self):
        for gateway in self:
            gateway.whatsapp_web_template_count = len(
                gateway.whatsapp_web_template_ids
            )

    @api.model_create_multi
    def create(self, vals_list):
        """Auto-generate the base gateway token hidden for WhatsApp Web."""
        for vals in vals_list:
            if vals.get("gateway_type") == "whatsapp_web" and not vals.get("token"):
                vals["token"] = secrets.token_urlsafe(24)
        return super().create(vals_list)

    def button_get_qr_code(self):
        """Get a QR code directly from the Python WhatsApp Web client."""
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("This gateway is not a WhatsApp Web gateway."))

        service = self.env["mail.gateway.whatsapp_web"]
        qr, error = service._fetch_qr_code(self)
        if qr:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("QR Code Generated"),
                    "type": "success",
                    "message": self.env._(
                        "Scan the QR code with your WhatsApp mobile app."
                    ),
                    "next": {
                        "type": "ir.actions.act_window",
                        "res_model": "whatsapp.web.qr.wizard",
                        "views": [[False, "form"]],
                        "view_mode": "form",
                        "target": "new",
                        "context": {
                            "default_qr_code": qr,
                            "default_gateway_id": self.id,
                        },
                    },
                },
            }
        raise UserError(
            error or self.env._("Failed to generate QR code. Check the connection.")
        )

    def button_check_connection(self):
        """Check the direct WhatsApp Web connection state."""
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("This gateway is not a WhatsApp Web gateway."))

        service = self.env["mail.gateway.whatsapp_web"]
        state, error = service._fetch_connection_state(self)
        if error:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("WhatsApp Web Connection Error"),
                    "type": "danger",
                    "message": error,
                    "sticky": True,
                },
            }

        if state == "connected":
            info, info_error = service._fetch_service_info(self)
            if info:
                self.write(
                    {
                        "whatsapp_web_phone_number": info.get(
                            "phoneNumber", self.whatsapp_web_phone_number
                        )
                        or self.whatsapp_web_phone_number,
                        "whatsapp_web_session_data": info.get(
                            "sessionData", self.whatsapp_web_session_data
                        )
                        or self.whatsapp_web_session_data,
                    }
                )
            elif info_error:
                _logger.warning("Failed to get phone info: %s", info_error)
        elif state == "unauthenticated":
            get_manager().stop_session(self.id, logout=False, delete_session=True)
            self.write(
                {
                    "whatsapp_web_session_data": False,
                    "whatsapp_web_phone_number": False,
                }
            )

        state_messages = {
            "connected": self.env._("Connected and ready"),
            "connecting": self.env._("Connecting..."),
            "qr": self.env._("Waiting for QR code scan"),
            "disconnected": self.env._("Disconnected"),
            "unauthenticated": self.env._(
                "Session expired, need to scan QR code again"
            ),
        }

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Connection State"),
                "type": "success" if state == "connected" else "warning",
                "message": state_messages.get(state, state),
                "sticky": False,
            },
        }

    def button_disconnect_whatsapp_web(self):
        """Disconnect and remove the local WhatsApp Web session."""
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("This gateway is not a WhatsApp Web gateway."))

        get_manager().stop_session(self.id, logout=True, delete_session=True)
        self.write(
            {
                "whatsapp_web_session_data": False,
                "whatsapp_web_phone_number": False,
                "whatsapp_web_initial_sync_done": False,
            }
        )

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Disconnected"),
                "type": "success",
                "message": self.env._("WhatsApp Web session has been disconnected."),
            },
        }

    def button_reconnect_whatsapp_web(self):
        """Force reconnect WhatsApp Web session without losing pairing."""
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("This gateway is not a WhatsApp Web gateway."))

        manager = get_manager()
        # Stop the existing client so a fresh one is created on next use.
        manager.stop_session(self.id, logout=False, delete_session=False)

        # Try to ensure a new session immediately.
        try:
            session = manager.ensure_session(self, fresh=False)
        except Exception as exc:
            _logger.exception("Failed to reconnect WhatsApp Web gateway %s", self.id)
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Reconnection Failed"),
                    "type": "danger",
                    "message": str(exc),
                    "sticky": True,
                },
            }

        # Wait briefly for the connection to establish.
        import time

        deadline = time.time() + 5
        while time.time() < deadline:
            with session.lock:
                state = session.state
            if state == "connected":
                break
            time.sleep(0.2)

        self.button_check_connection()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Reconnecting..."),
                "type": "info",
                "message": self.env._(
                    "WhatsApp Web reconnection started. Check the connection state."
                ),
                "sticky": False,
            },
        }

    def button_perform_initial_sync(self):
        """Sincronização Inicial - Baixar contatos e histórico de mensagens do WhatsApp Web.

        Executa a sincronização inicial completa:
        1. Busca todos os contatos do WhatsApp e cria/atualiza parceiros no Odoo
        2. Busca todos os grupos e cria/atualiza canais de discussão
        3. Busca o histórico recente de mensagens (últimas 50 por chat) para todos os canais
        4. Marca a sincronização inicial como concluída no gateway

        Útil para:
        - Primeira conexão do WhatsApp Web
        - Re-sincronizar se a sincronização automática falhou
        - Forçar nova sincronização completa
        """
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("Este gateway não é do WhatsApp Web."))

        if not self.whatsapp_web_connected:
            raise UserError(self.env._("O gateway WhatsApp Web não está conectado."))

        service = self.env["mail.gateway.whatsapp_web"]
        gateway = self

        # Executar sincronização inicial via RPC (para rodar no worker owner)
        _logger.info("MailGateway.button_perform_initial_sync: iniciando para gateway %s", self.id)
        try:
            result = service._run_manager_method(
                "perform_initial_sync",
                gateway,
                {"limit_per_chat": 50},
            )
            _logger.info("MailGateway.button_perform_initial_sync: result=%s", result)
        except Exception as exc:
            _logger.exception("Erro ao executar sincronização inicial para gateway %s", self.id)
            raise UserError(self.env._("Erro na sincronização inicial: %s") % exc)

        # Preparar resultado
        if isinstance(result, dict):
            stats = result
        else:
            _logger.warning("MailGateway.button_perform_initial_sync: result não é dict: %s (tipo: %s)", result, type(result).__name__)
            stats = {"contacts_synced": 0, "groups_synced": 0, "channels_created": 0,
                     "channels_updated": 0, "messages_synced": 0, "errors": []}

        result_msg = (
            f"Contatos sincronizados: {stats.get('contacts_synced', 0)}\n"
            f"Grupos sincronizados: {stats.get('groups_synced', 0)}\n"
            f"Canais criados: {stats.get('channels_created', 0)}\n"
            f"Canais atualizados: {stats.get('channels_updated', 0)}\n"
            f"Mensagens sincronizadas: {stats.get('messages_synced', 0)}"
        )

        errors = stats.get("errors", [])
        if errors:
            result_msg += f"\n\nErros ({len(errors)}):\n" + "\n".join(errors[:10])
            if len(errors) > 10:
                result_msg += f"\n... e mais {len(errors) - 10} erros"

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Sincronização Inicial Concluída"),
                "type": "success" if not errors else "warning",
                "message": result_msg,
                "sticky": True,
            },
        }

    def button_reset_initial_sync(self):
        """Resetar Sincronização Inicial - Permite executar a sincronização inicial novamente.

        Útil se a sincronização inicial falhou ou se você quer forçar uma nova
        sincronização completa de contatos e histórico.
        """
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("Este gateway não é do WhatsApp Web."))

        self.write({"whatsapp_web_initial_sync_done": False})

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Sincronização Inicial Resetada"),
                "type": "info",
                "message": self.env._(
                    "A flag de sincronização inicial foi resetada. "
                    "Clique em 'Sincronização Inicial' para executá-la novamente."
                ),
                "sticky": False,
            },
        }

    def action_view_whatsapp_web_templates(self):
        """Open the WhatsApp Web templates of this gateway."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "WhatsApp Web Templates",
            "res_model": "mail.whatsapp.template",
            "view_mode": "list,form",
            "domain": [("gateway_id", "=", self.id)],
            "context": {"default_gateway_id": self.id},
        }

    def button_import_whatsapp_template_from_gateway(self):
        """Import templates from another gateway into this one.

        Opens a wizard where the user chooses a source gateway (WhatsApp or
        WhatsApp Web) and its templates are copied to this gateway as drafts.
        """
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(
                self.env._("This gateway is not a WhatsApp Web gateway.")
            )
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Import Templates from Another Gateway"),
            "res_model": "whatsapp.web.template.import.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_gateway_id": self.id},
        }


    def unlink(self):
        manager = get_manager()
        for gateway in self:
            if gateway.gateway_type == "whatsapp_web":
                manager.stop_session(gateway.id, logout=False, delete_session=True)
        return super().unlink()

    @api.model
    def auto_connect_whatsapp_web_sessions(self):
        """Auto-connect WhatsApp Web gateways with persisted session."""
        return self._auto_connect_whatsapp_web_sessions()

    @api.model
    def _auto_connect_whatsapp_web_sessions(self):
        manager = get_manager()
        gateways = self.sudo().search(
            [
                ("gateway_type", "=", "whatsapp_web"),
                ("whatsapp_web_session_data", "!=", False),
            ]
        )
        for gateway in gateways:
            try:
                manager.ensure_session(gateway, fresh=False)
                _logger.info(
                    "Auto-connected WhatsApp Web gateway %s (%s)",
                    gateway.id,
                    gateway.name,
                )
            except Exception as exc:
                _logger.warning(
                    "Could not auto-connect WhatsApp Web gateway %s (%s): %s",
                    gateway.id,
                    gateway.name,
                    exc,
                )
        return True

    @api.model
    def _cron_auto_connect_whatsapp_web(self):
        """Auto-connect WhatsApp Web gateways periodically."""
        return self._auto_connect_whatsapp_web_sessions()

    @api.model
    def get_user_available_gateways(self, exclude_gateway_id=None):
        """Retorna os gateways WhatsApp disponíveis para o usuário atual.

        Usado pelo seletor de gateway no chatter/composer para permitir
        ao usuário escolher um gateway diferente do utilizado na conversa.

        :param exclude_gateway_id: ID do gateway a excluir (ex: o usado na
            conversa atual)
        :return: lista de dicionários {id, name, gateway_type, is_active}
        """
        Gateways = self.sudo()
        gateways = Gateways.search(
            [("gateway_type", "in", ("whatsapp", "whatsapp_web"))]
        )
        result = []
        for g in gateways:
            if exclude_gateway_id and g.id == exclude_gateway_id:
                continue
            # ``is_active`` é um campo definido pelo módulo
            # ``whatsapp_central_settings``. Pode não existir se esse módulo
            # não estiver instalado.
            is_active = g.is_active if "is_active" in g._fields else True
            result.append(
                {
                    "id": g.id,
                    "name": g.name,
                    "gateway_type": g.gateway_type,
                    "is_active": is_active,
                }
            )
        return result

    def button_fetch_whatsapp_web_history(self):
        """Buscar Histórico - Baixar mensagens antigas do WhatsApp Web.

        Busca o histórico de mensagens dos canais de gateway WhatsApp Web
        conectados e cria as mensagens no Odoo se ainda não existirem.
        Útil para sincronizar conversas antigas que não chegaram via webhook.
        """
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("Este gateway não é do WhatsApp Web."))

        if not self.whatsapp_web_connected:
            raise UserError(self.env._("O gateway WhatsApp Web não está conectado."))

        service = self.env["mail.gateway.whatsapp_web"]
        gateway = self
        manager = get_manager()

        messages_created = 0
        messages_skipped = 0
        errors = []
        channels_processed = 0

        # Buscar todos os canais de gateway deste gateway
        Channel = self.env["discuss.channel"].sudo()

        # Validacao: garantir que gateway.id existe
        if not gateway.id:
            raise UserError(self.env._("ID do gateway não está definido. Selecione um gateway válido e conectado."))

        channels = Channel.search([
            ("gateway_id", "=", gateway.id),
            ("channel_type", "=", "gateway"),
            ("gateway_channel_token", "!=", False),
        ])

        _logger.info(
            "Buscando histórico para %d canais do gateway %s",
            len(channels),
            gateway.id,
        )

        for channel in channels:
            channel_token = channel.gateway_channel_token
            if not channel_token:
                continue

            channels_processed += 1
            _logger.info(
                "Processando canal %s (%s) - token: %s",
                channel.id,
                channel.name,
                channel_token,
            )

            try:
                # Buscar histórico do chat (últimas 200 mensagens)
                history = manager.fetch_chat_history(gateway, channel_token, limit=200)
            except Exception as exc:
                error_msg = f"Canal {channel.name} ({channel_token}): {exc}"
                errors.append(error_msg)
                _logger.exception("Erro ao buscar histórico do canal %s", channel.id)
                continue

            if not history:
                _logger.info(
                    "Nenhuma mensagem no histórico do canal %s (%s)",
                    channel.id,
                    channel_token,
                )
                continue

            _logger.info(
                "Obtidas %d mensagens do histórico para canal %s",
                len(history),
                channel.id,
            )

            # Processar cada mensagem do histórico
            for msg in history:
                # Note: we no longer skip fromMe messages here, as they will
                # be processed normally. Duplicate detection is handled by
                # the _process_update method using gateway_message_id.
                msg_id = msg.get("id")
                if not msg_id:
                    continue

                # Verificar se a mensagem já existe (via notification)
                existing_notif = self.env["mail.notification"].sudo().search([
                    ("gateway_message_id", "=", msg_id),
                    ("gateway_channel_id", "=", channel.id),
                ], limit=1)

                if existing_notif:
                    messages_skipped += 1
                    continue

                # Criar a mensagem no canal
                try:
                    # Preparar update payload similar ao _receive_neonize_message.
                    # Para mensagens enviadas por nós (fromMe), o contato do
                    # canal é o destinatário (to), não o remetente (from).
                    is_from_me = bool(msg.get("fromMe"))
                    if is_from_me:
                        contact_wa_id = msg.get("to") or msg.get("chat_token") or ""
                        contact_name = (msg.get("to") or msg.get("chat_token") or "").split("@")[0]
                    else:
                        contact_wa_id = msg.get("from", "")
                        contact_name = msg.get("from", "")

                    update = {
                        "messages": [msg],
                        "contacts": [{
                            "wa_id": contact_wa_id,
                            "profile": {
                                "name": contact_name,
                            },
                        }],
                    }

                    # Processar a mensagem - verificar se foi criada com sucesso
                    # _receive_update pode não criar mensagem se o conteúdo não atender
                    # aos requisitos de _process_update (ex: mídia sem media_bytes)
                    service._receive_update(channel, update)

                    # Verificar se a notificação foi criada (indica que mensagem foi postada)
                    new_notif = self.env["mail.notification"].sudo().search([
                        ("gateway_message_id", "=", msg_id),
                        ("gateway_channel_id", "=", channel.id),
                    ], limit=1)

                    if new_notif and new_notif.mail_message_id:
                        messages_created += 1
                    else:
                        # Mensagem não foi criada (conteúdo incompatível, mídia sem bytes, etc.)
                        # Ainda assim consideramos como processada para evitar loop infinito
                        messages_skipped += 1

                except Exception as exc:
                    error_msg = f"Msg {msg_id} no canal {channel.name}: {exc}"
                    errors.append(error_msg)
                    _logger.exception("Erro ao processar mensagem histórica %s", msg_id)

        # Preparar resultado
        result = (
            f"Processados {channels_processed} canais.\n"
            f"Mensagens criadas: {messages_created}\n"
            f"Mensagens já existentes (puladas): {messages_skipped}"
        )

        if errors:
            result += f"\n\nErros ({len(errors)}):\n" + "\n".join(errors[:10])
            if len(errors) > 10:
                result += f"\n... e mais {len(errors) - 10} erros"

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Busca de Histórico Concluída"),
                "type": "success" if not errors else "warning",
                "message": result,
                "sticky": True,
            },
        }

    def button_import_whatsapp_web_group_names(self):
        """Atualizar Nomes - Importar nomes dos grupos e sincronizar canais.

        Faz tudo que o antigo "Atualizar Canais" fazia:
        1. Cria/garante canal "Não Atribuídos"
        2. Importa nomes dos grupos do WhatsApp Web e atualiza canais
        3. Reprocessa mensagens existentes para criar canais faltantes
        4. Renomeia canais de grupos com o subject real do grupo
        5. Cria notificações de gateway para mensagens órfãs
        """
        self.ensure_one()
        if self.gateway_type != "whatsapp_web":
            raise UserError(self.env._("Este gateway não é do WhatsApp Web."))

        service = self.env["mail.gateway.whatsapp_web"]
        gateway = self

        messages_processed = 0
        channels_created = 0
        channels_verified = 0
        groups_renamed = 0
        errors = []
        channel_names = []

        # 1. Canal "Não Atribuídos" não é mais criado automaticamente, pois cada
        # contato não cadastrado agora recebe seu próprio canal individual.
        # Mantido apenas para compatibilidade (botão manual se necessário).
        # Descomente abaixo se quiser reativar:
        # try:
        #     unassigned_channel = service._get_or_create_unassigned_channel(gateway)
        #     channels_created += 1
        #     channel_names.append(unassigned_channel.name)
        #     self._ensure_user_is_channel_member(unassigned_channel)
        #     channels_verified += 1
        #     _logger.info(
        #         "Canal 'Não Atribuídos' criado/garantido para gateway %s",
        #         gateway.id,
        #     )
        # except Exception as exc:
        #     errors.append(f"Erro ao criar canal 'Não Atribuídos': {exc}")
        #     _logger.exception("Erro ao criar canal 'Não Atribuídos'")

        # 2. Importar nomes dos grupos do WhatsApp Web
        manager = get_manager()
        try:
            groups = manager.list_groups(self)
        except Exception as exc:
            _logger.exception("Falha ao listar grupos do WhatsApp Web")
            raise UserError(
                self.env._("Não foi possível listar os grupos do WhatsApp Web: %s", exc)
            )

        Channel = self.env["discuss.channel"].sudo()
        updated = 0
        not_found = []
        for grp in groups:
            jid = grp.get("jid") or ""
            name = grp.get("name") or ""
            if not jid or not name:
                continue
            # O token do canal para grupos é o JID @g.us
            channel = Channel.search(
                [
                    ("gateway_id", "=", self.id),
                    ("gateway_channel_token", "=", jid),
                ],
                limit=1,
            )
            if channel:
                clean_name = self._clean_group_name(name)
                clean_existing = self._clean_group_name(channel.name)
                vals = {}
                if clean_existing != clean_name:
                    vals["name"] = clean_name
                if channel.whatsapp_group_subject != clean_name:
                    vals["whatsapp_group_subject"] = clean_name
                if vals:
                    channel.write(vals)
                    updated += 1
            else:
                not_found.append(name or jid)

        _logger.info(
            "Importados %d nomes de grupos do WhatsApp Web para gateway %s (%d não encontrados)",
            updated,
            self.id,
            len(not_found),
        )

        # 3. Buscar canais de gateway whatsapp_web via notificações
        Notification = self.env["mail.notification"].sudo()
        notifications = Notification.search(
            [
                ("gateway_type", "=", "whatsapp_web"),
                ("gateway_channel_id", "!=", False),
            ]
        )

        _logger.info(
            "Atualização: encontradas %d notificações de gateway whatsapp_web para gateway %s",
            len(notifications),
            gateway.id,
        )

        seen_channels = set()
        for notif in notifications:
            channel = notif.gateway_channel_id
            if not channel or channel.id in seen_channels:
                continue
            seen_channels.add(channel.id)
            channels_verified += 1
            channel_names.append(channel.name)

            _logger.info(
                "Atualização: canal %s (nome='%s', token='%s', grupo_subject='%s')",
                channel.id,
                channel.name,
                channel.gateway_channel_token,
                channel.whatsapp_group_subject or "",
            )

            # Garantir que o usuário atual seja membro do canal
            self._ensure_user_is_channel_member(channel)

            channel_token = channel.gateway_channel_token
            if not channel_token:
                _logger.warning(
                    "Atualização: canal %s não tem gateway_channel_token, pulando",
                    channel.id,
                )
                continue

            # Renomear canais de grupos (@g.us) - sempre tenta obter subject real
            if channel_token.endswith("@g.us"):
                # Pular apenas se já temos o subject salvo E o nome já está correto (comparação limpa)
                clean_existing = self._clean_group_name(channel.name)
                clean_subject = self._clean_group_name(channel.whatsapp_group_subject) if channel.whatsapp_group_subject else None
                if clean_subject and clean_existing == clean_subject:
                    _logger.info(
                        "Atualização: canal %s já tem subject correto '%s', pulando",
                        channel.id,
                        channel.name,
                    )
                else:
                    group_subject, error = self._get_group_subject_for_channel(
                        gateway, service, channel, channel_token
                    )
                    clean_group_subject = self._clean_group_name(group_subject) if group_subject else None
                    clean_existing = self._clean_group_name(channel.name)
                    if clean_group_subject and clean_existing != clean_group_subject:
                        try:
                            channel.sudo().write({"name": clean_group_subject})
                            groups_renamed += 1
                            channel_names.append(clean_group_subject)
                            _logger.info(
                                "Canal de grupo %s renomeado para '%s'",
                                channel.id,
                                clean_group_subject,
                            )
                        except Exception as exc:
                            errors.append(
                                f"Erro ao renomear canal de grupo {channel.id}: {exc}"
                            )
                            _logger.exception(
                                "Erro ao renomear canal de grupo %s", channel.id
                            )
                    elif error:
                        errors.append(f"Grupo {channel_token}: {error}")

        # 4. Também buscar canais de grupo diretamente no discuss.channel
        direct_channels = Channel.search(
            [
                ("gateway_id", "=", gateway.id),
                ("channel_type", "=", "gateway"),
                ("gateway_channel_token", "like", "%@g.us"),
            ]
        )

        _logger.info(
            "Atualização: encontrados %d canais de grupo diretamente no discuss.channel",
            len(direct_channels),
        )

        for channel in direct_channels:
            if channel.id in seen_channels:
                continue
            seen_channels.add(channel.id)
            channels_verified += 1
            channel_names.append(channel.name)

            _logger.info(
                "Atualização: canal direto %s (nome='%s', token='%s', grupo_subject='%s')",
                channel.id,
                channel.name,
                channel.gateway_channel_token,
                channel.whatsapp_group_subject or "",
            )

            # Garantir que o usuário atual seja membro do canal
            self._ensure_user_is_channel_member(channel)

            channel_token = channel.gateway_channel_token
            if not channel_token:
                continue

            if channel_token.endswith("@g.us"):
                clean_existing = self._clean_group_name(channel.name)
                clean_subject = self._clean_group_name(channel.whatsapp_group_subject) if channel.whatsapp_group_subject else None
                if clean_subject and clean_existing == clean_subject:
                    _logger.info(
                        "Atualização: canal direto %s já tem subject correto '%s', pulando",
                        channel.id,
                        channel.name,
                    )
                else:
                    group_subject, error = self._get_group_subject_for_channel(
                        gateway, service, channel, channel_token
                    )
                    clean_group_subject = self._clean_group_name(group_subject) if group_subject else None
                    clean_existing = self._clean_group_name(channel.name)
                    if clean_group_subject and clean_existing != clean_group_subject:
                        try:
                            channel.sudo().write({"name": clean_group_subject})
                            groups_renamed += 1
                            channel_names.append(clean_group_subject)
                            _logger.info(
                                "Canal de grupo %s renomeado para '%s'",
                                channel.id,
                                clean_group_subject,
                            )
                        except Exception as exc:
                            errors.append(
                                f"Erro ao renomear canal de grupo {channel.id}: {exc}"
                            )
                            _logger.exception(
                                "Erro ao renomear canal de grupo %s", channel.id
                            )
                    elif error:
                        errors.append(f"Grupo {channel_token}: {error}")

        # 5. Buscar mensagens de gateway whatsapp_web que não têm notificação de gateway
        Message = self.env["mail.message"].sudo()
        orphan_messages = Message.search(
            [
                ("gateway_type", "=", "whatsapp_web"),
                ("gateway_notification_ids", "=", False),
                ("model", "=", "discuss.channel"),
            ],
            limit=1000,
        )

        for msg in orphan_messages:
            channel = self.env["discuss.channel"].sudo().browse(msg.res_id)
            if not channel.exists():
                continue
            try:
                self.env["mail.notification"].sudo().create(
                    {
                        "mail_message_id": msg.id,
                        "gateway_channel_id": channel.id,
                        "notification_type": "gateway",
                        "gateway_type": "whatsapp_web",
                    }
                )
                messages_processed += 1
                channel_names.append(channel.name)
                self._ensure_user_is_channel_member(channel)
            except Exception as exc:
                errors.append(
                    f"Erro ao criar notificação para mensagem {msg.id}: {exc}"
                )

        # Preparar resultado
        result = (
            f"Processadas {messages_processed} mensagens, "
            f"{channels_created} canais criados, "
            f"{channels_verified} canais verificados, "
            f"{groups_renamed} grupos renomeados, "
            f"{updated} nomes de grupos importados.\n"
        )

        if channel_names:
            result += "\nCanais:\n- " + "\n- ".join(sorted(set(channel_names)))

        if errors:
            result += "\n\nErros:\n" + "\n".join(errors)

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Atualização Concluída"),
                "type": "success" if not errors else "warning",
                "message": result,
                "sticky": True,
            },
        }

    @api.model
    def _clean_group_name(self, name):
        """Limpar nome do grupo removendo prefixos de protobuf como 'Name:'.

        Args:
            name: Nome original do canal

        Returns:
            Nome limpo sem prefixos como 'Name:', 'Topic:', etc.
        """
        if not name:
            return name
        # Remover prefixos comuns de representação protobuf
        prefixes_to_remove = [
            "Name:",
            "Topic:",
            "GroupName:",
            "GroupTopic:",
            "name:",
            "topic:",
        ]
        cleaned = name.strip()
        for prefix in prefixes_to_remove:
            if cleaned.startswith(prefix):
                cleaned = cleaned[len(prefix):].strip()
                break
        return cleaned

    def _ensure_user_is_channel_member(self, channel):
        """Garantir que o usuário atual seja membro do canal para vê-lo no Discuss."""
        self.ensure_one()
        current_partner = self.env.user.partner_id
        if not current_partner:
            return False
        already_member = channel.channel_member_ids.filtered(
            lambda m: m.partner_id.id == current_partner.id
        )
        if already_member:
            return True
        try:
            channel.sudo().write(
                {
                    "channel_member_ids": [
                        Command.create({"partner_id": current_partner.id})
                    ]
                }
            )
            _logger.info(
                "Usuário %s adicionado como membro do canal %s (%s)",
                self.env.user.login,
                channel.id,
                channel.name,
            )
            return True
        except Exception as exc:
            _logger.warning(
                "Não foi possível adicionar usuário %s ao canal %s: %s",
                self.env.user.login,
                channel.id,
                exc,
            )
            return False

    def _get_group_subject_for_channel(self, gateway, service, channel, channel_token):
        """Obter o subject de um grupo do WhatsApp.

        Ordem de prioridade:
        1. Subject salvo no campo whatsapp_group_subject do canal
        2. Obter via neonize (através do proxy RPC para o owner worker)
        3. Nome padrão baseado no token

        Retorna (subject, error_message).
        """
        # 1. Verificar se o canal já tem o subject salvo (mais confiável)
        if channel and channel.whatsapp_group_subject:
            _logger.info(
                "Grupo %s usando subject salvo no canal: %s",
                channel_token,
                channel.whatsapp_group_subject,
            )
            return channel.whatsapp_group_subject, None

        # 2. Tentar obter via neonize através do proxy (RPC para owner worker)
        try:
            group_subject = get_manager().get_group_subject(gateway, channel_token)
            if group_subject:
                # Salvar o subject no canal para uso futuro
                if channel and channel.whatsapp_group_subject != group_subject:
                    try:
                        channel.sudo().write(
                            {"whatsapp_group_subject": group_subject}
                        )
                        _logger.info(
                            "Salvo whatsapp_group_subject='%s' no canal %s",
                            group_subject,
                            channel.id,
                        )
                    except Exception as save_exc:
                        _logger.warning(
                            "Não foi salvar subject no canal %s: %s",
                            channel.id,
                            save_exc,
                        )
                return group_subject, None
        except Exception as exc:
            _logger.warning(
                "Erro ao obter subject do grupo %s via neonize: %s",
                channel_token,
                exc,
            )

        # 3. Sem subject: usar nome padrão baseado no token
        default_name = f"Grupo do WhatsApp ({channel_token.split('@')[0]})"
        _logger.info(
            "Grupo %s sem subject disponível, usando nome padrão: %s",
            channel_token,
            default_name,
        )
        return default_name, None

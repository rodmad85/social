# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo.tests.common import TransactionCase


class TestWhatsAppCentralSettings(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.settings = cls.env["res.config.settings"]
        cls.ICPSudo = cls.env["ir.config_parameter"].sudo()

    def _create_gateway(self, gateway_type, name):
        return self.env["mail.gateway"].sudo().create(
            {
                "name": name,
                "token": "token_%s" % gateway_type,
                "gateway_type": gateway_type,
                "is_active": True,
            }
        )

    def _create_channel(self, gateway):
        return self.env["discuss.channel"].sudo().create(
            {
                "name": "Canal Teste %s" % gateway.name,
                "channel_type": "gateway",
                "gateway_id": gateway.id,
                "gateway_channel_token": "5511999999999",
            }
        )

    def test_01_settings_fields_exist(self):
        """As 5 configurações do WhatsApp devem existir no res.config.settings."""
        expected_fields = [
            "wa_call_receive_user_ids",
            "wa_call_make_user_ids",
            "wa_template_edit_user_ids",
            "wa_call_provider_user_ids",
            "wa_call_default_provider_user_ids",
            "wa_unassigned_action",
            "wa_unassigned_user_id",
            "wa_conversation_menu_group_ids",
        ]
        for fname in expected_fields:
            self.assertIn(
                fname,
                self.settings._fields,
                "O campo %s não existe em res.config.settings." % fname,
            )

    def test_02_unassigned_action_default(self):
        """O valor padrão de mensagens não atribuídas deve ser 'list'."""
        settings = self.settings.create({})
        self.assertEqual(settings.wa_unassigned_action, "list")

    def test_03_onchange_with_saved_many2many(self):
        """Carregar as configurações com many2many já salvos não deve falhar.

        Regressão: get_values() retornava uma lista simples de ids para os
        campos many2many e o onchange quebrava com
        "TypeError: 'int' object is not subscriptable".
        """
        self.env["ir.config_parameter"].sudo().set_param(
            "whatsapp_central_settings.wa_call_make_user_ids",
            str(self.env.user.id),
        )
        fields_spec = {
            "wa_call_make_user_ids": {"fields": {"display_name": {}}},
            "wa_unassigned_action": {},
        }
        result = self.settings.onchange({}, [], fields_spec)
        self.assertIn("value", result)
        self.assertIn("wa_call_make_user_ids", result["value"])

    def test_04_provider_fields_saved_as_params(self):
        """Allowed/Default Provider devem ser persistidos em parâmetros."""
        ICPSudo = self.env["ir.config_parameter"].sudo()
        settings = self.settings.create(
            {
                "wa_call_provider_user_ids": [(6, 0, [self.env.user.id])],
                "wa_call_default_provider_user_ids": [(6, 0, [self.env.user.id])],
            }
        )
        settings.set_values()
        self.assertEqual(
            ICPSudo.get_param("whatsapp_central_settings.wa_call_provider_user_ids"),
            str(self.env.user.id),
        )
        self.assertEqual(
            ICPSudo.get_param(
                "whatsapp_central_settings.wa_call_default_provider_user_ids"
            ),
            str(self.env.user.id),
        )

    def test_05_sync_provider_fields_without_calling_module(self):
        """Sem o módulo de chamada, o sync não deve levantar exceção."""
        settings = self.settings.create(
            {
                "wa_call_provider_user_ids": [(6, 0, [self.env.user.id])],
                "wa_call_default_provider_user_ids": [(6, 0, [self.env.user.id])],
            }
        )
        has_provider_fields = (
            "provider_id" in self.env["res.users"]._fields
            and "provider_ids" in self.env["res.users"]._fields
        )
        settings._sync_call_provider_fields()
        if not has_provider_fields:
            self.assertFalse(self.env.user.provider_id)

    # -------------------------------------------------------------------------
    # Testes de migração de gateway de conversas
    # -------------------------------------------------------------------------

    def test_06_check_migration_same_gateway(self):
        """Conversa com gateway igual ao configurado não precisa de migração."""
        self.ICPSudo.set_param(
            "whatsapp_central_settings.wa_gateway_type", "whatsapp"
        )
        gateway_wa = self._create_gateway("whatsapp", "Gateway API Oficial")
        channel = self._create_channel(gateway_wa)

        result = self.settings.check_conversation_gateway_migration(channel.id)
        self.assertFalse(result.get("need_migration"))
        self.assertEqual(result.get("current_gateway_type"), "whatsapp")
        self.assertEqual(result.get("target_gateway_type"), "whatsapp")
        self.assertNotIn("wizard_action", result)

    def test_07_check_migration_different_gateway(self):
        """Conversa com gateway diferente do configurado precisa de migração."""
        self.ICPSudo.set_param(
            "whatsapp_central_settings.wa_gateway_type", "whatsapp_web"
        )
        gateway_wa = self._create_gateway("whatsapp", "Gateway API Oficial")
        channel = self._create_channel(gateway_wa)

        result = self.settings.check_conversation_gateway_migration(channel.id)
        self.assertTrue(result.get("need_migration"))
        self.assertEqual(result.get("current_gateway_type"), "whatsapp")
        self.assertEqual(result.get("target_gateway_type"), "whatsapp_web")
        self.assertIn("wizard_action", result)
        self.assertEqual(result["wizard_action"]["res_model"], "whatsapp.gateway.migration.wizard")

    def test_08_check_migration_inverse(self):
        """Conversa em WhatsApp Web com gateway configurado como API Oficial."""
        self.ICPSudo.set_param(
            "whatsapp_central_settings.wa_gateway_type", "whatsapp"
        )
        gateway_web = self._create_gateway("whatsapp_web", "Gateway WhatsApp Web")
        channel = self._create_channel(gateway_web)

        result = self.settings.check_conversation_gateway_migration(channel.id)
        self.assertTrue(result.get("need_migration"))
        self.assertEqual(result.get("current_gateway_type"), "whatsapp_web")
        self.assertEqual(result.get("target_gateway_type"), "whatsapp")

    def test_09_check_migration_non_whatsapp_channel(self):
        """Canal não-gateway não dispara verificação de migração."""
        self.ICPSudo.set_param(
            "whatsapp_central_settings.wa_gateway_type", "whatsapp"
        )
        channel = self.env["discuss.channel"].sudo().create(
            {
                "name": "Canal Comum",
                "channel_type": "channel",
            }
        )

        result = self.settings.check_conversation_gateway_migration(channel.id)
        self.assertFalse(result.get("need_migration"))

    def test_10_migrate_conversation_gateway(self):
        """Migração atualiza gateway do canal, mensagens e notificações."""
        self.ICPSudo.set_param(
            "whatsapp_central_settings.wa_gateway_type", "whatsapp_web"
        )
        gateway_wa = self._create_gateway("whatsapp", "Gateway API Oficial")
        gateway_web = self._create_gateway("whatsapp_web", "Gateway WhatsApp Web")
        channel = self._create_channel(gateway_wa)

        # Cria uma mensagem no canal para testar a atualização de gateway_type
        message = self.env["mail.message"].sudo().create(
            {
                "body": "Mensagem de teste",
                "model": "discuss.channel",
                "res_id": channel.id,
                "message_type": "comment",
                "gateway_type": "whatsapp",
                "author_id": self.env.user.partner_id.id,
            }
        )

        # Cria uma notificação gateway para testar a atualização
        notification = self.env["mail.notification"].sudo().create(
            {
                "mail_message_id": message.id,
                "gateway_channel_id": channel.id,
                "notification_type": "gateway",
                "gateway_type": "whatsapp",
            }
        )

        result = self.settings.migrate_conversation_gateway(
            channel.id, "whatsapp_web"
        )
        self.assertTrue(result)

        # Verifica se o gateway do canal foi atualizado
        channel.invalidate_cache()
        self.assertEqual(channel.gateway_id.id, gateway_web.id)

        # Verifica se o gateway_type da mensagem foi atualizado
        message.invalidate_cache()
        self.assertEqual(message.gateway_type, "whatsapp_web")

        # Verifica se o gateway_type da notificação foi atualizado
        notification.invalidate_cache()
        self.assertEqual(notification.gateway_type, "whatsapp_web")

    def test_11_wizard_confirm_migration(self):
        """O wizard de confirmação migra a conversa para o gateway configurado."""
        self.ICPSudo.set_param(
            "whatsapp_central_settings.wa_gateway_type", "whatsapp_web"
        )
        gateway_wa = self._create_gateway("whatsapp", "Gateway API Oficial")
        gateway_web = self._create_gateway("whatsapp_web", "Gateway WhatsApp Web")
        channel = self._create_channel(gateway_wa)

        wizard = self.env["whatsapp.gateway.migration.wizard"].create(
            {
                "channel_id": channel.id,
                "current_gateway_type": "whatsapp",
                "target_gateway_type": "whatsapp_web",
            }
        )

        result = wizard.action_confirm_migration()

        self.assertTrue(wizard.confirmed)
        channel.invalidate_cache()
        self.assertEqual(channel.gateway_id.id, gateway_web.id)
        self.assertEqual(result["type"], "ir.actions.client")
        self.assertEqual(result["tag"], "display_notification")

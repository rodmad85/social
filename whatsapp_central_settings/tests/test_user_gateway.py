# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo.tests.common import TransactionCase


class TestWhatsAppUserGateway(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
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

    def _create_user(self, name, login, message_gateway=None, call_gateway=None):
        return self.env["res.users"].sudo().create(
            {
                "name": name,
                "login": login,
                "email": "%s@example.com" % login,
                "groups_id": [
                    (6, 0, [self.env.ref("base.group_user").id])
                ],
                "wa_message_gateway_id": (
                    message_gateway.id if message_gateway else False
                ),
                "wa_call_gateway_id": (
                    call_gateway.id if call_gateway else False
                ),
            }
        )

    # ------------------------------------------------------------------
    # Campos em res.users
    # ------------------------------------------------------------------

    def test_01_user_fields_exist(self):
        """Os campos de gateway por usuário devem existir em res.users."""
        self.assertIn("wa_message_gateway_id", self.env["res.users"]._fields)
        self.assertIn("wa_call_gateway_id", self.env["res.users"]._fields)

    def test_02_user_gateway_default_false(self):
        """Os campos de gateway devem ser False por padrão."""
        user = self._create_user("Usuário Teste", "user_teste")
        self.assertFalse(user.wa_message_gateway_id)
        self.assertFalse(user.wa_call_gateway_id)

    def test_03_user_gateway_set_and_read(self):
        """Deve ser possível definir e ler o gateway por usuário."""
        gateway_wa = self._create_gateway("whatsapp", "Gateway API Oficial")

        user = self._create_user(
            "Usuário com Gateway",
            "user_gw",
            message_gateway=gateway_wa,
            call_gateway=gateway_wa,
        )
        self.assertEqual(user.wa_message_gateway_id.id, gateway_wa.id)
        self.assertEqual(user.wa_call_gateway_id.id, gateway_wa.id)

    # ------------------------------------------------------------------
    # Métodos get_user_*_gateway do res.config.settings
    # ------------------------------------------------------------------

    def test_04_get_user_message_gateway_user_configured(self):
        """get_user_message_gateway retorna o gateway configurado no usuário."""
        gateway_wa = self._create_gateway("whatsapp", "Gateway API Oficial")

        self.ICPSudo.set_param(
            "whatsapp_central_settings.wa_gateway_type", "whatsapp"
        )

        user = self._create_user(
            "Usuário com Gateway",
            "user_gw_web",
            message_gateway=gateway_wa,
        )

        settings = self.env["res.config.settings"]
        result = settings.get_user_message_gateway(user)
        self.assertEqual(result.id, gateway_wa.id)

    def test_05_get_user_message_gateway_falls_back_to_global(self):
        """get_user_message_gateway retorna o gateway global quando o usuário
        não tem gateway configurado."""
        gateway_wa = self._create_gateway("whatsapp", "Gateway API Oficial")
        gateway_wa.write({"is_active": True})

        self.ICPSudo.set_param(
            "whatsapp_central_settings.wa_gateway_type", "whatsapp"
        )

        user = self._create_user("Usuário sem Gateway", "user_nogw")

        settings = self.env["res.config.settings"]
        result = settings.get_user_message_gateway(user)
        self.assertEqual(result.id, gateway_wa.id)

    def test_06_get_user_call_gateway_user_configured(self):
        """get_user_call_gateway retorna o gateway configurado no usuário."""
        gateway_wa = self._create_gateway("whatsapp", "Gateway API Oficial")

        self.ICPSudo.set_param(
            "whatsapp_central_settings.wa_gateway_type", "whatsapp"
        )

        user = self._create_user(
            "Usuário com Gateway de Chamada",
            "user_call_gw",
            call_gateway=gateway_wa,
        )

        settings = self.env["res.config.settings"]
        result = settings.get_user_call_gateway(user)
        self.assertEqual(result.id, gateway_wa.id)

    def test_07_get_user_call_gateway_falls_back_to_global(self):
        """get_user_call_gateway retorna o gateway global quando o usuário
        não tem gateway de chamada configurado."""
        gateway_wa = self._create_gateway("whatsapp", "Gateway API Oficial")
        gateway_wa.write({"is_active": True})

        self.ICPSudo.set_param(
            "whatsapp_central_settings.wa_gateway_type", "whatsapp"
        )

        user = self._create_user(
            "Usuário sem Gateway de Chamada", "user_nocallgw"
        )

        settings = self.env["res.config.settings"]
        result = settings.get_user_call_gateway(user)
        self.assertEqual(result.id, gateway_wa.id)

    # ------------------------------------------------------------------
    # default_get do whatsapp.composer com gateway do usuário
    # ------------------------------------------------------------------

    def test_08_composer_default_uses_user_message_gateway(self):
        """O whatsapp.composer deve pré-selecionar o gateway de mensagens do
        usuário quando há múltiplos gateways disponíveis."""
        gateway_wa = self._create_gateway("whatsapp", "Gateway API Oficial")

        # Cria um segundo gateway para forçar find_gateway = True
        gateway_wa2 = self._create_gateway(
            "whatsapp", "Gateway API Oficial 2"
        )

        user = self._create_user(
            "Usuário Composer",
            "user_composer",
            message_gateway=gateway_wa,
        )

        self.env = self.env(user=user)

        result = self.env["whatsapp.composer"].default_get(
            ["gateway_id", "find_gateway"]
        )
        # Com múltiplos gateways, find_gateway é True, mas nosso gateway do
        # usuário deve ser pré-selecionado
        self.assertTrue(result.get("find_gateway"))
        self.assertEqual(result.get("gateway_id"), gateway_wa.id)

    def test_09_composer_default_falls_back_to_global(self):
        """O whatsapp.composer usa o gateway global quando o usuário não tem
        gateway configurado."""
        gateway_wa = self._create_gateway("whatsapp", "Gateway API Oficial")
        gateway_wa.write({"is_active": True})

        self.ICPSudo.set_param(
            "whatsapp_central_settings.wa_gateway_type", "whatsapp"
        )

        user = self._create_user("Usuário Sem Gateway", "user_nogw_composer")
        self.env = self.env(user=user)

        gateways = self.env["mail.gateway"].search(
            [("gateway_type", "=", "whatsapp")]
        )
        result = self.env["whatsapp.composer"].default_get(["gateway_id"])
        if len(gateways) == 1:
            self.assertEqual(result.get("gateway_id"), gateways.id)
        else:
            # Com múltiplos gateways e sem gateway do usuário, não há
            # pré-seleção
            self.assertNotIn("gateway_id", result)

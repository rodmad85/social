# Copyright 2026 Madooit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models, _


class WhatsappContactListWizard(models.TransientModel):
    _name = "whatsapp.contact.list.wizard"
    _description = "WhatsApp Contact List"

    contact_ids = fields.One2many(
        "whatsapp.contact.list.line",
        "wizard_id",
        string="Contatos",
    )
    search_term = fields.Char(string="Buscar")
    gateway_id = fields.Many2one("mail.gateway", string="Filtrar por Gateway")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        # Carregar contatos automaticamente
        contacts = self._get_whatsapp_contacts()
        lines = []
        for c in contacts:
            lines.append((0, 0, {
                "wizard_id": 0,  # Will be set on create
                "partner_id": c["id"],
                "name": c["name"],
                "phone": c["phone"],
                "gateway_name": c.get("gateway_name", ""),
            }))
        res["contact_ids"] = lines
        return res

    def _get_whatsapp_contacts(self):
        """Buscar todos os contatos que têm WhatsApp (phone_sanitized ou whatsapp_phone_ids)."""
        domain = [
            "|",
            ("phone_sanitized", "!=", False),
            ("whatsapp_phone_ids", "!=", False),
        ]
        if self.gateway_id:
            domain = ["&"] + domain + [
                ("gateway_channel_ids.gateway_id", "=", self.gateway_id.id)
            ]
        
        partners = self.env["res.partner"].search(domain, limit=500)
        
        result = []
        for p in partners:
            gateways = p.gateway_channel_ids.mapped("gateway_id.name")
            result.append({
                "id": p.id,
                "name": p.name,
                "phone": p.phone_sanitized or p.phone or "",
                "gateway_name": ", ".join(gateways),
            })
        return result

    def action_search(self):
        """Filtrar contatos."""
        self.ensure_one()
        contacts = self._get_whatsapp_contacts()
        
        if self.search_term:
            term = self.search_term.lower()
            contacts = [
                c for c in contacts
                if term in c["name"].lower() or term in c["phone"].lower()
            ]
        
        self.contact_ids.unlink()
        lines = []
        for c in contacts:
            lines.append((0, 0, {
                "wizard_id": self.id,
                "partner_id": c["id"],
                "name": c["name"],
                "phone": c["phone"],
                "gateway_name": c.get("gateway_name", ""),
            }))
        self.contact_ids = lines
        return {
            "type": "ir.actions.act_window",
            "res_model": "whatsapp.contact.list.wizard",
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_open_partner(self):
        """Abrir formulário do parceiro selecionado."""
        self.ensure_one()
        selected = self.contact_ids.filtered(lambda l: l.selected)
        if not selected:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Aviso"),
                    "message": _("Selecione um contato."),
                    "type": "warning",
                },
            }
        if len(selected) > 1:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Aviso"),
                    "message": _("Selecione apenas um contato."),
                    "type": "warning",
                },
            }
        return selected.partner_id.get_formview_action()


class WhatsappContactListLine(models.TransientModel):
    _name = "whatsapp.contact.list.line"
    _description = "WhatsApp Contact List Line"

    wizard_id = fields.Many2one(
        "whatsapp.contact.list.wizard",
        string="Wizard",
        required=True,
        ondelete="cascade",
    )
    partner_id = fields.Many2one("res.partner", string="Parceiro", required=True)
    name = fields.Char(string="Nome")
    phone = fields.Char(string="Telefone")
    gateway_name = fields.Char(string="Gateway(s)")
    selected = fields.Boolean(string="Selecionado")

# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    tipo = env["res.partner"]._fields.get("tipo")
    if not tipo or tipo.type != "selection":
        return
    rules = env["whatsapp.notification.rule"].search(
        [("partner_type_field", "=", False)]
    )
    if rules:
        rules.write({"partner_type_field": "tipo"})

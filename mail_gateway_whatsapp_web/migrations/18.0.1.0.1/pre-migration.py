# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).


def migrate(cr, version):
    """Remove the legacy service model renamed to mail.gateway.whatsapp_web."""
    if not version:
        return
    cr.execute(
        "DELETE FROM ir_model WHERE model = %s",
        ("mail.gateway.whatsapp.web",),
    )

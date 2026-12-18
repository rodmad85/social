# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

{
    "name": "Mail WhatsApp Web Gateway",
    "summary": "Set a gateway for WhatsApp Web via QR Code",
    "version": "18.0.1.0.0",
    "license": "AGPL-3",
    "author": "Madooit,Odoo Community Association (OCA)",
    "website": "https://github.com/OCA/social",
    "category": "Communications",
    "depends": ["mail_gateway", "phone_validation"],
    "external_dependencies": {"python": ["qrcode", "requests"]},
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "views/mail_gateway.xml",
        "views/mail_gateway_whatsapp_web_views.xml",
        "wizards/whatsapp_web_qr_wizard.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "mail_gateway_whatsapp_web/static/src/components/**/*",
        ],
    },
    "installable": True,
    "auto_install": False,
}

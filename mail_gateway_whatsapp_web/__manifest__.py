# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

{
    "name": "Mail WhatsApp Web Gateway",
    "summary": "Set a gateway for WhatsApp Web via QR Code",
    "version": "18.0.3.0.0",
    "license": "AGPL-3",
    "author": "Madooit,Odoo Community Association (OCA)",
    "website": "https://github.com/OCA/social",
    "category": "Communications",
    "depends": ["mail_gateway", "mail_gateway_whatsapp", "mail_gateway_whatsapp_chatter", "phone_validation", "sales_team"],
    "external_dependencies": {"python": ["neonize", "qrcode"]},
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "views/mail_whatsapp_web_template_views.xml",
        "views/mail_gateway.xml",
        "views/mail_gateway_whatsapp_web_views.xml",
        "views/whatsapp_assign_conversation_views.xml",
        "views/discuss_channel_transfer_views.xml",
        "wizards/whatsapp_web_qr_wizard.xml",
        "wizards/whatsapp_web_template_import.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "mail_gateway_whatsapp_web/static/src/components/**/*",
            "mail_gateway_whatsapp_web/static/src/xml/message_reactions.xml",
            "mail_gateway_whatsapp_web/static/src/xml/gateway_selector.xml",
            "mail_gateway_whatsapp_web/static/src/xml/composer_gateway_selector.xml",
        ],
    },
    "installable": True,
    "auto_install": False,
    "post_init_hook": "post_init_hook",
}

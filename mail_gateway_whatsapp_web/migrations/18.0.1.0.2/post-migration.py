# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).


def migrate(cr, version):
    """Re-associate orphaned gateway channels with WhatsApp Web.

    When another WhatsApp gateway was removed, the discuss.channel records kept
    their ``gateway_channel_token`` but lost ``gateway_id`` (NULL). As a result
    ``discuss.channel.message_post()`` skips creating the gateway notification
    and outgoing messages are never sent through WhatsApp Web.

    This migration:
    - associates every gateway channel without a gateway to the WhatsApp Web
      gateway;
    - normalizes ``gateway_channel_token`` to the ``5511999999999@c.us`` format
      used by the neonize client.
    """
    if not version:
        return
    cr.execute(
        """
        SELECT id FROM mail_gateway
        WHERE gateway_type = 'whatsapp_web'
        ORDER BY id
        LIMIT 1
        """
    )
    row = cr.fetchone()
    if not row:
        return
    whatsapp_web_gateway_id = row[0]

    cr.execute(
        """
        UPDATE discuss_channel
        SET gateway_id = %s
        WHERE channel_type = 'gateway'
          AND gateway_id IS NULL
        """,
        (whatsapp_web_gateway_id,),
    )

    cr.execute(
        """
        UPDATE discuss_channel
        SET gateway_channel_token = gateway_channel_token || '@c.us'
        WHERE channel_type = 'gateway'
          AND gateway_channel_token IS NOT NULL
          AND gateway_channel_token <> ''
          AND gateway_channel_token NOT LIKE '%@%'
        """
    )

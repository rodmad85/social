Mail WhatsApp Web Gateway
========================

This module provides a WhatsApp gateway for Odoo using WhatsApp Web via QR Code,
instead of the official Meta Business API.

Features
--------

* Connect WhatsApp to Odoo by scanning a QR code with your mobile phone
* No Meta Business API account required
* Direct Python integration powered by `neonize` (no external Node.js service)
* Send and receive text messages, images, videos, audio, documents, and stickers
* Support for location sharing and contacts
* Real-time message synchronization through the in-process WhatsApp client
* Session persistence in the Odoo data directory (no need to scan the QR code
  after every Odoo restart)

Architecture
------------

The module embeds the WhatsApp Web protocol client directly in Odoo using the
[neonize](https://github.com/Neonize/neonize) Python library:

* QR code generation and display
* WhatsApp Web authentication and session management
* Message sending and receiving
* Media download/upload

Each gateway runs its own `neonize` client in a background thread. The session
is stored as a SQLite database under the Odoo data directory
(`whatsapp_web_sessions/`).

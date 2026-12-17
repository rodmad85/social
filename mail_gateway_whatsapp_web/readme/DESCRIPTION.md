Mail WhatsApp Web Gateway
========================

This module provides a WhatsApp gateway for Odoo using WhatsApp Web via QR Code,
instead of the official Meta Business API.

Features
--------

* Connect WhatsApp to Odoo by scanning a QR code with your mobile phone
* No Meta Business API account required
* Send and receive text messages, images, videos, audio, documents, and stickers
* Support for location sharing and contacts
* Message templates support
* Webhook-based real-time message synchronization
* Session persistence (no need to scan QR code every restart)

Architecture
------------

This module works with a separate **Node.js service** that runs the
[whatsapp-web.js](https://github.com/pedroslopez/whatsapp-web.js) library.
The Node.js service handles:

* QR code generation and display
* WhatsApp Web authentication and session management
* Message sending and receiving
* Media download/upload
* Webhook delivery to Odoo

Odoo communicates with the service via REST API and receives incoming messages
via webhooks.
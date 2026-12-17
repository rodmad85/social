Usage
=====

Sending Messages
----------------

### From Chatter

1. Open any record with a phone number (Partner, Lead, etc.)
2. Click the **WhatsApp** button in the chatter
3. Select the WhatsApp Web gateway
4. Type your message or select a template
5. Click **Send**

### From WhatsApp Composer Wizard

The module adds a **WhatsApp Composer** wizard accessible from:
- Partner form view (action button)
- Any model with a phone field (via `_whatsapp_get_channel`)

### Using Templates

1. Create WhatsApp templates in **Settings > Technical > Email > WhatsApp Templates**
2. Templates must be approved by Meta (if using Business API) or work directly with Web
3. Select a template in the composer to use variables and buttons

Receiving Messages
------------------

Incoming messages appear automatically in the **Discuss** app under the
corresponding channel. The channel is created automatically when a new
contact messages the WhatsApp number.

Message Types Supported
-----------------------

* **Text** - Plain text messages with formatting (bold, italic, strikethrough, code)
* **Images** - JPG, PNG, WebP
* **Videos** - MP4
* **Audio** - Voice messages (OGG, MP3, AAC)
* **Documents** - PDF, DOC, DOCX, XLS, XLSX, PPT, PPTX, TXT
* **Stickers** - WebP
* **Location** - Google Maps link
* **Contacts** - vCard contacts

Session Management
------------------

* The Node.js service persists the session in the `SESSION_PATH` directory
* After initial QR code scan, the session survives restarts
* If session expires (WhatsApp logs out), click **Get QR Code** again
* Use **Disconnect** button to force logout and clear session

Multi-Company Support
---------------------

Each company can have its own WhatsApp Web gateway. The gateway is linked
to a company via the `company_id` field on `mail.gateway`.

Troubleshooting
---------------

### QR Code not appearing

1. Check if Node.js service is running: `pm2 status` or `curl http://localhost:3000/api/health`
2. Check service logs: `pm2 logs whatsapp-web-service`
3. Ensure Puppeteer dependencies are installed (Chrome/Chromium)

### Messages not syncing

1. Verify webhook URL is accessible from the service server
2. Check webhook secret matches in both Odoo and service `.env`
3. Check Odoo logs for webhook errors

### Media not downloading

1. Ensure service has permission to write to temp directory
2. Check media download endpoint implementation in service

### Session expires frequently

1. WhatsApp Web sessions can expire due to:
   - WhatsApp mobile app logging out
   - Too many linked devices (max 4)
   - Network issues
   - WhatsApp security updates
2. Consider running service on a stable network with dedicated IP
Installation
============

Prerequisites
-------------

1. **Node.js 18+** installed on the server
2. **Odoo 18.0** with `mail_gateway` module installed
3. Network connectivity between Odoo and the Node.js service

Node.js Service Setup
---------------------

1. Create a directory for the service:

   ```bash
   mkdir -p /opt/whatsapp-web-service
   cd /opt/whatsapp-web-service
   ```

2. Initialize a Node.js project:

   ```bash
   npm init -y
   ```

3. Install dependencies:

   ```bash
   npm install whatsapp-web.js qrcode-terminal express body-parser cors axios
   ```

4. Create the service file (`index.js`):

   ```javascript
   // See CONFIGURE.md for complete service implementation
   ```

5. Run the service:

   ```bash
   node index.js
   ```

   For production, use PM2:

   ```bash
   npm install -g pm2
   pm2 start index.js --name whatsapp-web-service
   pm2 startup
   pm2 save
   ```

Odoo Module Installation
------------------------

1. Copy this module to your Odoo addons path
2. Update the Apps list
3. Install **Mail WhatsApp Web Gateway** (`mail_gateway_whatsapp_web`)
Configuration
=============

Node.js Service Configuration
-----------------------------

Create a complete `index.js` for the WhatsApp Web service:

```javascript
const { Client, LocalAuth, MessageMedia } = require('whatsapp-web.js');
const qrcode = require('qrcode-terminal');
const express = require('express');
const bodyParser = require('body-parser');
const cors = require('cors');
const axios = require('axios');
const fs = require('fs');
const path = require('path');

// Configuration
const CONFIG = {
  port: process.env.PORT || 3000,
  serviceToken: process.env.SERVICE_TOKEN || 'your-secure-token',
  verifyToken: process.env.VERIFY_TOKEN || 'your-verify-token',
  webhookSecret: process.env.WEBHOOK_SECRET || 'your-webhook-secret',
  odooUrl: process.env.ODOO_URL || 'http://localhost:8069',
  odooGatewayId: parseInt(process.env.ODOO_GATEWAY_ID) || 1,
  sessionPath: process.env.SESSION_PATH || './session',
};

// Express app
const app = express();
app.use(cors());
app.use(bodyParser.json({ limit: '50mb' }));
app.use(bodyParser.urlencoded({ extended: true, limit: '50mb' }));

// Auth middleware
const authMiddleware = (req, res, next) => {
  const token = req.headers.authorization?.replace('Bearer ', '');
  if (token !== CONFIG.serviceToken) {
    return res.status(401).json({ error: 'Unauthorized' });
  }
  next();
};

// WhatsApp Client
const client = new Client({
  authStrategy: new LocalAuth({
    clientId: 'odoo-whatsapp',
    dataPath: CONFIG.sessionPath,
  }),
  puppeteer: {
    headless: true,
    args: [
      '--no-sandbox',
      '--disable-setuid-sandbox',
      '--disable-dev-shm-usage',
      '--disable-accelerated-2d-canvas',
      '--no-first-run',
      '--no-zygote',
      '--single-process',
      '--disable-gpu',
    ],
  },
});

// Store session data
let sessionData = null;
let isConnected = false;
let clientInfo = null;

// QR Code generation
client.on('qr', async (qr) => {
  console.log('QR Code received');
  qrcode.generate(qr, { small: true });
  
  // Store QR for Odoo to fetch
  sessionData = { qr, timestamp: Date.now() };
  
  // Send QR to Odoo via webhook if needed
  try {
    await axios.post(`${CONFIG.odooUrl}/mail/gateway/webhook/whatsapp_web/${CONFIG.odooGatewayId}`, {
      type: 'qr',
      qr: qr,
    }, {
      headers: { 'X-WhatsApp-Signature': `sha256=${require('crypto').createHmac('sha256', CONFIG.webhookSecret).update(JSON.stringify({type: 'qr', qr})).digest('hex')}` }
    });
  } catch (e) {
    console.error('Failed to send QR to Odoo:', e.message);
  }
});

// Ready event
client.on('ready', async () => {
  console.log('WhatsApp Web is ready!');
  isConnected = true;
  clientInfo = client.info;
  sessionData = { connected: true, phoneNumber: client.info.wid.user };
  
  // Notify Odoo
  try {
    await axios.post(`${CONFIG.odooUrl}/mail/gateway/webhook/whatsapp_web/${CONFIG.odooGatewayId}`, {
      type: 'state',
      state: 'connected',
      phoneNumber: client.info.wid.user,
      sessionData: JSON.stringify(await client.getSession()),
    }, {
      headers: { 'X-WhatsApp-Signature': `sha256=${require('crypto').createHmac('sha256', CONFIG.webhookSecret).update(JSON.stringify({type: 'state', state: 'connected'})).digest('hex')}` }
    });
  } catch (e) {
    console.error('Failed to notify Odoo:', e.message);
  }
});

// Authentication failure
client.on('auth_failure', (msg) => {
  console.error('Authentication failed:', msg);
  isConnected = false;
  sessionData = { error: msg };
});

// Disconnected
client.on('disconnected', (reason) => {
  console.log('Disconnected:', reason);
  isConnected = false;
  sessionData = { disconnected: true, reason };
  
  // Notify Odoo
  axios.post(`${CONFIG.odooUrl}/mail/gateway/webhook/whatsapp_web/${CONFIG.odooGatewayId}`, {
    type: 'state',
    state: 'disconnected',
    reason: reason,
  }, {
    headers: { 'X-WhatsApp-Signature': `sha256=${require('crypto').createHmac('sha256', CONFIG.webhookSecret).update('disconnected').digest('hex')}` }
  }).catch(() => {});
});

// Incoming messages
client.on('message', async (message) => {
  if (message.fromMe) return; // Skip own messages
  
  const payload = {
    type: 'message',
    messages: [formatMessage(message)],
    contacts: [{ wa_id: message.from, profile: { name: message._data.notifyName } }],
  };
  
  await sendToOdoo(payload);
});

// Message status updates
client.on('message_ack', async (message, ack) => {
  const statusMap = {
    0: 'pending',
    1: 'sent',
    2: 'delivered',
    3: 'read',
    4: 'played',
  };
  
  if (ack >= 1) {
    const payload = {
      type: 'status',
      statuses: [{
        id: message.id._serialized,
        status: statusMap[ack] || 'sent',
        timestamp: Math.floor(Date.now() / 1000),
        recipient_id: message.to,
      }],
    };
    
    await sendToOdoo(payload);
  }
});

// Format message for Odoo
function formatMessage(msg) {
  const formatted = {
    id: msg.id._serialized,
    from: msg.from,
    to: msg.to,
    timestamp: Math.floor(msg.timestamp * 1000),
    type: msg.type,
    fromMe: msg.fromMe,
  };
  
  switch (msg.type) {
    case 'chat':
    case 'text':
      formatted.body = msg.body;
      break;
    case 'image':
    case 'video':
    case 'document':
    case 'sticker':
    case 'audio':
      formatted.mediaKey = msg.mediaKey;
      formatted.mediaType = msg.type;
      formatted.mimetype = msg.mimetype;
      formatted.fileName = msg.filename || `${msg.id._serialized}.${msg.mimetype?.split('/')[1] || 'bin'}`;
      formatted.caption = msg.body || '';
      break;
    case 'location':
      formatted.location = {
        latitude: msg.location.latitude,
        longitude: msg.location.longitude,
      };
      break;
    case 'vcard':
    case 'multi_vcard':
      formatted.contacts = msg.vCards?.map(v => ({ displayName: v.displayName })) || [];
      break;
  }
  
  return formatted;
}

// Send payload to Odoo
async function sendToOdoo(payload) {
  try {
    const signature = require('crypto')
      .createHmac('sha256', CONFIG.webhookSecret)
      .update(JSON.stringify(payload))
      .digest('hex');
    
    await axios.post(
      `${CONFIG.odooUrl}/mail/gateway/webhook/whatsapp_web/${CONFIG.odooGatewayId}`,
      payload,
      {
        headers: {
          'Content-Type': 'application/json',
          'X-WhatsApp-Signature': `sha256=${signature}`,
        },
        timeout: 10000,
      }
    );
  } catch (e) {
    console.error('Failed to send to Odoo:', e.message);
  }
}

// API Routes

// Health check
app.get('/api/health', (req, res) => {
  res.json({ status: 'ok', connected: isConnected });
});

// Get QR code
app.get('/api/qr', authMiddleware, (req, res) => {
  if (sessionData && sessionData.qr) {
    res.json({ qr: sessionData.qr });
  } else if (isConnected) {
    res.json({ qr: null, connected: true });
  } else {
    res.status(404).json({ error: 'QR not available yet' });
  }
});

// Get connection state
app.get('/api/state', authMiddleware, (req, res) => {
  let state = 'disconnected';
  if (isConnected) state = 'connected';
  else if (sessionData && sessionData.qr) state = 'qr';
  else if (sessionData && sessionData.error) state = 'unauthenticated';
  
  res.json({ state });
});

// Get client info
app.get('/api/info', authMiddleware, (req, res) => {
  if (isConnected && clientInfo) {
    const session = client.getSession();
    res.json({
      phoneNumber: clientInfo.wid.user,
      sessionData: JSON.stringify(session),
    });
  } else {
    res.status(404).json({ error: 'Not connected' });
  }
});

// Send text message
app.post('/api/send-message', authMiddleware, async (req, res) => {
  try {
    const { to, text } = req.body;
    const chatId = to.includes('@') ? to : `${to}@c.us`;
    const message = await client.sendMessage(chatId, text);
    res.json({ id: message.id._serialized, status: 'sent' });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// Send media
app.post('/api/send-media', authMiddleware, async (req, res) => {
  try {
    const { to, mediaId, mediaType, filename } = req.body;
    const chatId = to.includes('@') ? to : `${to}@c.us`;
    
    // Media ID from WhatsApp Web is the actual media object
    // We need to download and re-send or use the media directly
    // For simplicity, this assumes mediaId is a base64 data URL or similar
    const media = MessageMedia.fromFilePath(mediaId); // Adjust based on your storage
    const message = await client.sendMessage(chatId, media, {
      sendMediaAsDocument: mediaType === 'document',
      caption: filename,
    });
    res.json({ id: message.id._serialized, status: 'sent' });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// Upload media (receive from Odoo)
app.post('/api/upload-media', authMiddleware, async (req, res) => {
  try {
    const { fileName, mimetype, data } = req.body;
    const buffer = Buffer.from(data, 'base64');
    const media = new MessageMedia(mimetype, data, fileName);
    
    // Save to temp file for sending
    const tempPath = path.join('/tmp', `whatsapp_${Date.now()}_${fileName}`);
    fs.writeFileSync(tempPath, buffer);
    
    res.json({ mediaId: tempPath }); // Return path for send-media
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// Download media (send to Odoo)
app.post('/api/download-media', authMiddleware, async (req, res) => {
  try {
    const { mediaKey, mediaType } = req.body;
    // In whatsapp-web.js, we need to download from the message
    // This is a simplified version - you'd need to track messages
    res.status(501).json({ error: 'Not implemented - requires message tracking' });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// Logout
app.post('/api/logout', authMiddleware, async (req, res) => {
  try {
    await client.logout();
    isConnected = false;
    sessionData = null;
    res.json({ success: true });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// Start server
app.listen(CONFIG.port, '0.0.0.0', () => {
  console.log(`WhatsApp Web service running on port ${CONFIG.port}`);
});

// Initialize WhatsApp client
client.initialize().catch(console.error);

// Graceful shutdown
process.on('SIGINT', async () => {
  console.log('Shutting down...');
  await client.destroy();
  process.exit(0);
});
```

Environment Variables
---------------------

Create a `.env` file:

```env
PORT=3000
SERVICE_TOKEN=your-secure-random-token
VERIFY_TOKEN=your-verify-token
WEBHOOK_SECRET=your-webhook-secret
ODOO_URL=https://your-odoo.com
ODOO_GATEWAY_ID=1
SESSION_PATH=./session
```

Odoo Gateway Configuration
--------------------------

1. Go to **Settings > Technical > Email > Mail Gateways**
2. Create a new gateway with **Gateway Type** = "WhatsApp Web"
3. Fill in:
   - **WhatsApp Web Service URL**: `http://localhost:3000` (or your service URL)
   - **Service API Token**: Same as `SERVICE_TOKEN` in `.env`
   - **Webhook Verify Token**: Same as `VERIFY_TOKEN` in `.env`
   - **Webhook Secret**: Same as `WEBHOOK_SECRET` in `.env`
4. Save the gateway
5. Click **Get QR Code** and scan with WhatsApp mobile app
6. Once connected, the phone number will appear

Webhook URL
-----------

The webhook URL for the service to call Odoo is:

```
https://your-odoo.com/mail/gateway/webhook/whatsapp_web/<gateway_id>
```

Replace `<gateway_id>` with the database ID of your gateway record.
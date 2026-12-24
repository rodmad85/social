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

### Canais individuais por contato não cadastrado

Mensagens recebidas de contatos que **não estão cadastrados** (sem um
`res.partner` vinculado ao gateway) agora criam **um canal individual por
contato**, nomeado com o nome do contato (pushname) ou o número de telefone.
Isso permite que cada conversa seja gerenciada separadamente no Discuss, sem
misturar mensagens de contatos diferentes em um único canal.

O campo **Canal Não Atribuído** no formulário do gateway WhatsApp Web é
mantido apenas para compatibilidade e não é mais usado para roteamento
automático de mensagens.

### Grupos do WhatsApp

Mensagens recebidas de grupos do WhatsApp geram um canal próprio por grupo,
nomeado com o assunto do grupo (quando possível obtê-lo pelo cliente
neonize). O token do canal é o JID do grupo, então cada grupo continua na
sua própria conversa no Discuss.

### Apagar mensagens

Mensagens recebidas por um gateway podem ser apagadas. A ação de servidor
**"Apagar Mensagem do WhatsApp Web"** está disponível em `mail.message` e
remove a notificação de gateway e a mensagem do chatter. Apenas mensagens
vinculadas a uma notificação de gateway podem ser removidas dessa forma,
evitando excluir mensagens comuns do chatter por engano.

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

Media processing for stickers, voice notes, videos and thumbnails requires
`ffmpeg`/`ffprobe` installed on the Odoo server.

Session Management
------------------

* The WhatsApp Web session is persisted locally in
  `<data_dir>/whatsapp_web_sessions/`
* After the initial QR code scan, the session survives reconnect and Odoo
  restarts
* If the session expires or WhatsApp logs out, click **Get QR Code** again
* Use **Disconnect** to force logout and clear the local session

Multi-Company Support
---------------------

Each company can have its own WhatsApp Web gateway. The gateway is linked
to a company via the `company_id` field on `mail.gateway`.

Troubleshooting
---------------

### QR Code not appearing

1. Check the Odoo server logs for neonize connection errors
2. Verify network access to WhatsApp servers
3. Click **Check Connection** to inspect the gateway state

### Messages not syncing

1. Verify the gateway is connected (**Check Connection**)
2. Check Odoo logs for processing errors

### Media not downloading / sending

1. Install `ffmpeg` and `ffprobe` on the Odoo server
2. Check the Odoo server logs for media download errors

### Session expires frequently

1. WhatsApp Web sessions can expire due to:
   - WhatsApp mobile app logging out
   - Too many linked devices (max 4)
   - Network issues
   - WhatsApp security updates
2. Consider running Odoo on a stable network with a dedicated IP

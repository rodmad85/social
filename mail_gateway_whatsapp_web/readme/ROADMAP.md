Roadmap
=======

Planned Features
----------------

### v18.0.2.0.0
- [x] Canal individual por contato não cadastrado (substitui "Não Atribuídos")
- [x] Canais para grupos do WhatsApp
- [x] Recurso de apagar mensagens recebidas por gateway
- [ ] Support for WhatsApp Business features (catalogs, flows)
- [x] Message reactions support
- [ ] Poll messages support
- [ ] Improved media handling (progress, thumbnails)
- [ ] Multi-device support (WhatsApp Web multi-device beta)

### v18.0.3.0.0
- [x] Group chat support
- [ ] Broadcast lists
- [ ] Message scheduling
- [ ] Auto-reply / Away messages
- [ ] Chatbot integration (keyword-based responses)

### v18.0.4.0.0
- [ ] End-to-end encryption verification
- [ ] Backup/restore session via Odoo UI
- [ ] Multiple WhatsApp numbers per gateway
- [ ] Analytics dashboard (message volume, response times)
- [ ] Integration with Odoo Helpdesk/CRM for ticket creation

Known Limitations
-----------------

* Session tied to single client instance (WhatsApp Web limitation)
* No official Meta support - use at own risk
* Media processing requires FFmpeg (`ffmpeg`/`ffprobe`) on the Odoo server
* Group chats not fully supported yet
* QR code must be scanned manually (no headless login)
* Multi-worker deployments can start separate clients per process

Contributing
------------

Contributions are welcome! Please read our [CONTRIBUTORS.md](CONTRIBUTORS.md)
for guidelines.

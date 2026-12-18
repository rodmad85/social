Configuration
=============

Odoo Gateway Configuration
--------------------------

1. Go to **Settings > Technical > Email > Mail Gateways**
2. Create a new gateway with **Gateway Type** = "WhatsApp Web"
3. Save the gateway
4. Click **Get QR Code**
5. Open WhatsApp on your mobile phone and scan the QR code
   (**Settings > Linked Devices > Link a Device**)
6. Once connected, the **Phone Number** field is filled and messages can be
   sent and received directly from Odoo

No external service URL, API token or webhook URL needs to be configured.

Session Persistence
-------------------

The WhatsApp Web session is saved automatically in the Odoo data directory:

```
<data_dir>/whatsapp_web_sessions/gateway_<id>
```

After the first QR scan, the session is reused on reconnection and across Odoo
restarts. Use the **Disconnect** button to log out and remove the local session
file.

Troubleshooting
---------------

* **QR code not appearing**: verify network connectivity from the Odoo server
  to the WhatsApp servers and check the Odoo logs for neonize errors.
* **Media sending fails**: install `ffmpeg` and `ffprobe` on the Odoo server.
* **Session expired / logged out**: click **Disconnect**, then **Get QR Code**
  and scan again with your phone.

Multiple Workers
----------------

The neonize client runs in a background thread inside the Odoo process and the
sessions are kept in memory. It is compatible with Odoo's prefork workers
(`workers > 0`):

* neonize is imported lazily, only inside the worker that runs the clients
  (its Go runtime cannot be loaded before `os.fork()`).
* The first worker handling a WhatsApp Web operation takes an exclusive lock
  (`manager.lock` in the sessions directory) and becomes the owner of all
  neonize clients, serving the other workers through a loopback HTTP socket
  registered in `manager.json`.
* If the owner worker is recycled (memory/request limits), the next WhatsApp
  Web operation elects a new owner, which reconnects from the persisted
  session files.

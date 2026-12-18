Installation
============

Prerequisites
-------------

1. **Odoo 18.0** with `mail_gateway` module installed
2. Python package **neonize** (and its dependencies) installed in the Odoo
   Python environment
3. **FFmpeg** (`ffmpeg` and `ffprobe`) installed on the server for media
   processing (stickers, voice notes, videos, thumbnails)

Python Dependencies
-------------------

Install the module Python dependencies in the same environment used by Odoo:

```bash
pip install neonize qrcode
```

The module manifest declares `neonize` and `qrcode` as external Python
dependencies. If they are missing, Odoo will show the module as not installable.

FFmpeg (Optional but Recommended)
---------------------------------

Plain text messages and simple images work without FFmpeg. Voice notes, videos,
stickers and thumbnail generation require FFmpeg:

```bash
# Debian / Ubuntu
sudo apt-get install ffmpeg

# RHEL / Fedora
sudo dnf install ffmpeg
```

Odoo Module Installation
------------------------

1. Copy this module to your Odoo addons path
2. Update the Apps list
3. Install **Mail WhatsApp Web Gateway** (`mail_gateway_whatsapp_web`)

# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

from . import hooks  # noqa: F401  (kept for explicit hook import)
from . import models
from . import wizards
from . import controllers


def post_init_hook(env):
    env["mail.gateway"].sudo().auto_connect_whatsapp_web_sessions()

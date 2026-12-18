/* @odoo-module */

import { patch } from "@web/core/utils/patch";
import { Message } from "@mail/core/common/message_model";
import { Record } from "@mail/core/common/record";

patch(Message.prototype, {
    /** @type {string|undefined} */
    gateway_type: Record.attr(undefined),
});

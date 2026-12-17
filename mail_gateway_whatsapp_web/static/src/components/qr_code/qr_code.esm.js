/** @odoo-module **/

import {Component, useState} from "@odoo/owl";
import {registry} from "@web/core/registry";

export class QrCode extends Component {
    static template = "mail_gateway_whatsapp_web.QrCode";
    static props = {
        qrCode: {type: String, optional: true},
        qrCodeImage: {type: String, optional: true},
        state: {type: String, optional: true, default: "waiting"},
        onCheckConnection: {type: Function, optional: true},
        onRefreshQr: {type: Function, optional: true},
        checking: {type: Boolean, optional: true, default: false},
        refreshing: {type: Boolean, optional: true, default: false},
    };

    setup() {
        this.state = useState({
            qrCode: this.props.qrCode,
            qrCodeImage: this.props.qrCodeImage,
            status: this.props.state,
        });
    }
}

registry.category("components").add("mail_gateway_whatsapp_web.QrCode", QrCode);

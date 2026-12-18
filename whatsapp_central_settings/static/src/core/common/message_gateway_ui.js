/* @odoo-module */

import { patch } from "@web/core/utils/patch";
import { Message } from "@mail/core/common/message";
import { useState, onWillStart } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";

const WHATSAPP_GATEWAY_TYPES = ["whatsapp", "whatsapp_web"];

const GATEWAY_LABELS = {
    whatsapp: _t("WhatsApp API Oficial (Meta)"),
    whatsapp_web: _t("WhatsApp Web (QR Code)"),
};

const GATEWAY_ICONS = {
    whatsapp: "fa fa-phone",
    whatsapp_web: "fa fa-globe",
};

patch(Message.prototype, {
    setup() {
        super.setup();

        this.orm = useService("orm");
        this.notification = useService("notification");
        this.availableGateways = useState({ gateways: [] });
        this.selectedGatewayType = this.message.gateway_type || "whatsapp";
        this.gatewayOpen = useState(false);

        onWillStart(async () => {
            await this._loadAvailableGateways();
        });
    },

    GATEWAY_LABELS,
    GATEWAY_ICONS,

    async _loadAvailableGateways() {
        try {
            const gateways = await this.orm.call(
                "res.config.settings",
                "get_available_whatsapp_gateways",
                [[]]
            );
            this.availableGateways.gateways = gateways || [];
            if (this.message.gateway_type) {
                this.selectedGatewayType = this.message.gateway_type;
            }
        } catch (error) {
            console.error(
                "whatsapp_central_settings: erro ao carregar gateways",
                error
            );
        }
    },

    get isWhatsappMessage() {
        return WHATSAPP_GATEWAY_TYPES.includes(this.message.gateway_type);
    },

    get gatewayList() {
        return this.availableGateways.gateways || [];
    },

    get currentGatewayLabel() {
        return (
            GATEWAY_LABELS[this.message.gateway_type] ||
            this.message.gateway_type
        );
    },

    get currentGatewayIcon() {
        return GATEWAY_ICONS[this.message.gateway_type] || "fa fa-globe";
    },

    toggleGatewayDropdown() {
        this.gatewayOpen.value = !this.gatewayOpen.value;
    },

    async changeMessageGateway(targetGatewayType) {
        if (targetGatewayType === this.message.gateway_type) {
            this.gatewayOpen.value = false;
            return;
        }

        try {
            await this.orm.call(
                "res.config.settings",
                "change_message_gateway",
                [this.message.id, targetGatewayType]
            );
            this.selectedGatewayType = targetGatewayType;
            this.message.gateway_type = targetGatewayType;
            this.gatewayOpen.value = false;
        } catch (error) {
            console.error(
                "whatsapp_central_settings: erro ao alterar gateway da mensagem",
                error
            );
            this.gatewayOpen.value = false;
            this.notification.add(
                _t("Erro ao alterar o gateway da mensagem."),
                { title: _t("Erro"), type: "danger" }
            );
        }
    },
});

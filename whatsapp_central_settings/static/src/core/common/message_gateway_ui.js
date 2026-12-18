/* @odoo-module */

import { patch } from "@web/core/utils/patch";
import { Message } from "@mail/core/common/message";
import { useState, onWillStart } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { useDropdownState } from "@web/core/dropdown/dropdown_hooks";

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

        console.log("[whatsapp_central_settings] Message patch setup called, gateway_type:", this.message.gateway_type);

        this.orm = useService("orm");
        this.notification = useService("notification");
        this.gatewayDropdown = useDropdownState();
        this.availableGateways = useState({});
        this.selectedGatewayType = this.message.gateway_type || "whatsapp";

        onWillStart(async () => {
            console.log("[whatsapp_central_settings] Message onWillStart, loading gateways");
            await this._loadAvailableGateways();
        });
    },

    // Mapeamentos de label e ícone por tipo de gateway (usados no template)
    GATEWAY_LABELS,
    GATEWAY_ICONS,

    /**
     * Carrega os gateways WhatsApp disponíveis para preencher o combobox.
     */
    async _loadAvailableGateways() {
        try {
            const gateways = await this.orm.call(
                "res.config.settings",
                "get_available_whatsapp_gateways",
                [[]]
            );
            this.availableGateways.gateways = gateways || [];
            // Define o gateway atual da mensagem como selecionado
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

    /**
     * Retorna true se a mensagem é do WhatsApp (qualquer gateway).
     */
    get isWhatsappMessage() {
        return WHATSAPP_GATEWAY_TYPES.includes(this.message.gateway_type);
    },

    /**
     * Retorna a lista de gateways disponíveis.
     */
    get gatewayList() {
        return this.availableGateways.gateways || [];
    },

    /**
     * Retorna o rótulo do gateway atual da mensagem.
     */
    get currentGatewayLabel() {
        return (
            GATEWAY_LABELS[this.message.gateway_type] ||
            this.message.gateway_type
        );
    },

    /**
     * Retorna o ícone do gateway atual da mensagem.
     */
    get currentGatewayIcon() {
        return GATEWAY_ICONS[this.message.gateway_type] || "fa fa-globe";
    },

    /**
     * Abre o dropdown de seleção de gateway.
     */
    openGatewayDropdown(ev) {
        ev.stopPropagation();
        this.gatewayDropdown.open = true;
    },

    /**
     * Altera o gateway da mensagem para o tipo selecionado.
     */
    async changeMessageGateway(targetGatewayType) {
        if (targetGatewayType === this.message.gateway_type) {
            this.gatewayDropdown.open = false;
            return;
        }

        try {
            await this.orm.call(
                "res.config.settings",
                "change_message_gateway",
                [this.message.id, targetGatewayType]
            );
            this.selectedGatewayType = targetGatewayType;
            // Atualiza o modelo local para refletir a mudança
            this.message.gateway_type = targetGatewayType;
            this.gatewayDropdown.open = false;
        } catch (error) {
            console.error(
                "whatsapp_central_settings: erro ao alterar gateway da mensagem",
                error
            );
            this.gatewayDropdown.open = false;
            this.notification.add(
                _t("Erro ao alterar o gateway da mensagem."),
                { title: _t("Erro"), type: "danger" }
            );
        }
    },
});

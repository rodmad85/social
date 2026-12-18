/* @odoo-module */

import { patch } from "@web/core/utils/patch";
import { Thread } from "@mail/core/common/thread";
import { onMounted, onWillUpdateProps } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";

const WHATSAPP_GATEWAY_TYPES = ["whatsapp", "whatsapp_web"];

patch(Thread.prototype, {
    setup() {
        super.setup();

        console.log("[whatsapp_central_settings] Thread patch setup called");

        this.orm = useService("orm");
        this.action = useService("action");

        onMounted(() => {
            const thread = this.props.thread;
            if (thread) {
                this._checkWhatsAppGatewayMigration(thread);
            }
        });

        // Quando a thread (conversa) muda, verifica se precisa de migração de
        // gateway WhatsApp. Isso cobre conversas abertas diretamente no
        // Discuss, não apenas pelo menu "WhatsApp - Conversas".
        onWillUpdateProps((nextProps) => {
            const nextThread = nextProps.thread;
            const currentThread = this.props.thread;
            console.log("[whatsapp_central_settings] Thread onWillUpdateProps, nextThread:", nextThread?.id, "currentThread:", currentThread?.id);
            if (
                nextThread &&
                (!currentThread || nextThread.id !== currentThread.id)
            ) {
                this._checkWhatsAppGatewayMigration(nextThread);
            }
        });
    },

    /**
     * Verifica se a thread (conversa) do WhatsApp precisa de migração de
     * gateway e, se sim, abre o wizard de confirmação.
     */
    async _checkWhatsAppGatewayMigration(thread) {
        try {
            // Só considera threads de canais gateway do WhatsApp
            if (thread.model !== "discuss.channel") {
                return;
            }
            const channelId = thread.id;
            if (!channelId) {
                return;
            }

            // Busca os dados do canal para verificar se é do WhatsApp
            const channel = await this.orm.call(
                "discuss.channel",
                "read",
                [[channelId], ["gateway_id", "channel_type"]]
            );
            if (!channel || channel.length === 0) {
                return;
            }
            const channelData = channel[0];
            if (channelData.channel_type !== "gateway") {
                return;
            }

            const gatewayId = channelData.gateway_id;
            if (!gatewayId || gatewayId.length === 0) {
                return;
            }

            // Busca o tipo do gateway
            const gateway = await this.orm.call(
                "mail.gateway",
                "read",
                [[gatewayId[0]], ["gateway_type"]]
            );
            if (!gateway || gateway.length === 0) {
                return;
            }

            const currentGatewayType = gateway[0].gateway_type;
            if (!WHATSAPP_GATEWAY_TYPES.includes(currentGatewayType)) {
                return;
            }

            // Verifica se precisa de migração chamando o método do backend
            const migrationResult = await this.orm.call(
                "res.config.settings",
                "check_conversation_gateway_migration",
                [[channelId]]
            );

            if (migrationResult && migrationResult.need_migration) {
                // Abre o wizard de confirmação de migração
                await this.action.doAction(
                    migrationResult.wizard_action,
                    {}
                );
            }
        } catch (error) {
            // Não bloqueia a abertura da conversa em caso de erro na verificação
            console.error(
                "whatsapp_central_settings: erro ao verificar migração de gateway",
                error
            );
        }
    },
});

import {Composer} from "@mail/core/common/composer";
import {patch} from "@web/core/utils/patch";

patch(Composer.prototype, {
    get isSendButtonDisabled() {
        const isSendButtonDisabled = super.isSendButtonDisabled;
        if (this.props.type !== "gateway") {
            return isSendButtonDisabled;
        }
        // WhatsApp Web (direct connection via neonize) does not require a
        // Meta-approved template nor a prior conversation: messages can be
        // sent freely at any time.  Only the official WhatsApp cloud API
        // gateway enforces the 24h template rule.
        const isWhatsappWeb = this.thread?.gateway_notifications?.some(
            (n) => n.gateway_type === "whatsapp_web"
        );
        if (isWhatsappWeb) {
            return isSendButtonDisabled;
        }
        if (!this.thread?.has_whatsapp_conversation) {
            return (
                isSendButtonDisabled ||
                !this.thread?.gateway_notifications?.every(
                    (n) => n.whatsapp_template_id
                )
            );
        }
        return isSendButtonDisabled;
    },
});

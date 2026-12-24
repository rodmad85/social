import {_t} from "@web/core/l10n/translation";
import {threadActionsRegistry} from "@mail/core/common/thread_actions";

// Remove original thread actions from mail_gateway
threadActionsRegistry.remove("open-gw-new-partner");
threadActionsRegistry.remove("open-gw-profile");

// Add new thread actions for mail_gateway_whatsapp_messages
threadActionsRegistry
    .add("whatsapp-new-partner", {
        condition(component) {
            const thread = component.thread;
            if (
                thread?.model !== "discuss.channel" ||
                (component.props.chatWindow && !component.props.chatWindow.isOpen)
            ) {
                return false;
            }
            // Only show for WhatsApp Web gateway channels
            // thread.gateway is an object {id, name, type} from the store
            return thread.gateway?.type === "whatsapp_web";
        },
        icon: "fa fa-fw fa-address-book",
        name: _t("New Partner"),
        async open(component) {
            const thread = component.thread;
            const orm = component.env.services.orm;
            
            // Check if it's a WhatsApp group (@g.us)
            const isGroup = thread.gateway_channel_token?.endsWith("@g.us");
            
            if (isGroup) {
                // Open wizard to show group participants and create partners
                await component.env.services.action.doAction({
                    type: "ir.actions.act_window",
                    res_model: "whatsapp.group.participant.wizard",
                    context: {
                        default_channel_id: thread.id,
                        default_gateway_id: thread.gateway?.id || thread.gateway_id,
                    },
                    views: [[false, "form"]],
                    target: "new",
                });
            } else {
                // For individual chats, use the original guest manage wizard
                if (thread._guestChecked) {
                    if (!thread._cachedGuestId) return;
                    await component.env.services.action.doAction({
                        type: "ir.actions.act_window",
                        res_model: "mail.guest.manage",
                        context: {default_guest_id: thread._cachedGuestId[0]},
                        views: [[false, "form"]],
                        target: "new",
                    });
                    return;
                }
                const members = await orm.silent.searchRead(
                    "discuss.channel.member",
                    [["channel_id", "=", thread.id]],
                    ["guest_id"]
                );
                const guestMembers = members.filter((m) => m.guest_id);
                if (guestMembers.length === 1) {
                    thread._cachedGuestId = guestMembers[0].guest_id;
                } else {
                    thread._cachedGuestId = null;
                }
                thread._guestChecked = true;
                component.render?.();
                if (thread._cachedGuestId) {
                    await component.env.services.action.doAction({
                        type: "ir.actions.act_window",
                        res_model: "mail.guest.manage",
                        context: {default_guest_id: thread._cachedGuestId[0]},
                        views: [[false, "form"]],
                        target: "new",
                    });
                }
            }
        },
        iconLarge: "fa fa-fw fa-lg fa-address-book",
        sequence: 18,
    })
    .add("whatsapp-client", {
        condition(component) {
            const thread = component.thread;
            if (
                thread?.model !== "discuss.channel" ||
                (component.props.chatWindow && !component.props.chatWindow.isOpen)
            ) {
                return false;
            }
            // Only show for WhatsApp Web gateway channels
            // thread.gateway is an object {id, name, type} from the store
            return thread.gateway?.type === "whatsapp_web";
        },
        icon: "fa fa-fw fa-users",
        name: _t("Client"),
        async open(component) {
            const thread = component.thread;
            const isGroup = thread.gateway_channel_token?.endsWith("@g.us");
            
            if (isGroup) {
                // For WhatsApp groups: list only participants who are registered contacts
                await component.env.services.action.doAction({
                    type: "ir.actions.act_window",
                    res_model: "whatsapp.group.participant.wizard",
                    context: {
                        default_channel_id: thread.id,
                        default_gateway_id: thread.gateway?.id || thread.gateway_id,
                        default_only_registered: true,
                        default_readonly_view: true,
                    },
                    views: [[false, "form"]],
                    target: "new",
                });
            } else {
                // For individual chats: list all WhatsApp contacts
                await component.env.services.action.doAction({
                    type: "ir.actions.act_window",
                    res_model: "whatsapp.contact.list.wizard",
                    context: {
                        default_channel_id: thread.id,
                    },
                    views: [[false, "form"]],
                    target: "new",
                });
            }
        },
        iconLarge: "fa fa-fw fa-lg fa-users",
        sequence: 17,
    });

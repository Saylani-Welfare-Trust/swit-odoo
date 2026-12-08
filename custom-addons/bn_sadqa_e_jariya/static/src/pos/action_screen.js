/** @odoo-module */

import { ActionButton } from "@bn_pos_custom_action/app/action_button/action_button";
import { ActionScreen } from "@bn_pos_custom_action/app/action_screen/action_screen";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";

// The group is read once with the Actions button, like the other programs:
// reading it when the Actions menu opens needs the server, so offline the menu never opened.
patch(ActionButton.prototype, {
    async setup() {
        await super.setup(...arguments);
        this.pos._sadqaJariya = await this.env.services.user.hasGroup(
            "bn_sadqa_e_jariya.group_sadqa_jariya_pos_action"
        );
    },
});

patch(ActionScreen.prototype, {
    get sadqaJariyaAccess() {
        return !!this.pos._sadqaJariya;
    },

    clickRecordSJ() {
        this.notification.add(
            _t("Sadqa e Jariya disbursements are processed through Bank, not POS."),
            { type: "warning" }
        );
    },
});

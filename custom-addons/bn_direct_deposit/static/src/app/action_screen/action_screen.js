/** @odoo-module */

import { ActionScreen } from "@bn_pos_custom_action/app/action_screen/action_screen";
import { ProvisionalPopup } from "@bn_pos_custom_action/app/provisional_popup/provisional_popup";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import {_t} from "@web/core/l10n/translation";


patch(ActionScreen.prototype, {
    get checkDirectDepositAccess(){
        return this.pos._directDeposit || false;
    },

    
    async clickRecordDD() {
        const order = this.pos.get_order();
        const donor = order.partner ? order.partner : null;
        const orderLines = order.get_orderlines();
        const favor = order.favor;

        if (!donor) {
            return this.popup.add(ErrorPopup, {
                title: _t("Error"),
                body: "Please select a donor first..."
            });
        }

        // kept on this POS: the bank can be chosen offline too
        const bankList = await this.pos.bnDdRefreshBanks();

        if (!orderLines || orderLines.length === 0) {
            return this.popup.add(ErrorPopup, {
                title: _t("Error"),
                body: "Please add at least one product to the order..."
            });
        }

        const amount = order.get_total_with_tax();

        await this.openActionPopup(ProvisionalPopup, {
            donor_id: donor.id,
            bank_id: bankList,
            donor_name: donor.name,
            favor: favor,
            orderLines: orderLines,
            amount: amount,
            action_type: "dd"
        });
    }
});
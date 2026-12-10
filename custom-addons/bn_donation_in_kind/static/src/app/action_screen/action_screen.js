/** @odoo-module */

import { ActionScreen } from "@bn_pos_custom_action/app/action_screen/action_screen";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { DonationInKindFormPopup } from "../din_form/din_form_popup";

patch(ActionScreen.prototype, {
    get checkDonationInKindAccess() {
        return this.pos._donationInKind || false;
    },

    // Opens the Donation In Kind form (Draft): the products are added there,
    // not through the cart.
    async clickRecordDonationInKind() {
        if (!this.pos.get_order().get_partner()) {
            return this.popup.add(ErrorPopup, {
                title: _t("Error"),
                body: _t("Please select a donor first..."),
            });
        }
        await this.openActionPopup(DonationInKindFormPopup, {});
    },
});

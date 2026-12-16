/** @odoo-module */

import { ActionScreen } from "@bn_pos_custom_action/app/action_screen/action_screen";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { OpenContractFormPopup } from "./oc_form_popup";

patch(ActionScreen.prototype, {
    get checkAdvanceDonationAccess() {
        return this.pos._advanceDonation || false;
    },

    /**
     * Advance Donation: the Open Contract form (like Donation In Kind). The
     * products given from the donor's contract, or the money the donor
     * deposits to it, are entered there, not through the cart.
     */
    async clickAdvanceDonation() {
        if (!this.pos.get_order().get_partner()) {
            return this.popup.add(ErrorPopup, {
                title: _t("Advance Donation"),
                body: _t("Select the donor (customer) first."),
            });
        }
        await this.openActionPopup(OpenContractFormPopup, {});
    },
});

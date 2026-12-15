/** @odoo-module */

import { ActionScreen } from "@bn_pos_custom_action/app/action_screen/action_screen";
import { patch } from "@web/core/utils/patch";
import { DonationBoxPopup } from "../donation_box_popup/donation_box_popup";
import {ErrorPopup} from "@point_of_sale/app/errors/popups/error_popup";
import {_t} from "@web/core/l10n/translation";


patch(ActionScreen.prototype, {
    get checkDonationBoxAccess(){
        return this.pos._donationBox || false;
    },

    async clickRecordDonation() {
        // fresh from the server, else (offline) the collections kept on this POS
        const data = await this.pos.bnBoxList();
        if (!data.collections.length) {
            this.popup.add(ErrorPopup, {
                title: _t("Error"),
                body: data.offline
                    ? _t("No donation collections are kept on this POS (offline). They are loaded once the connection is back.")
                    : _t("No donation collections were found for today %s.", new Date().toLocaleDateString("en-GB")),
            });
            return;
        }
        this.popup.add(DonationBoxPopup, {
            collection_ids: data.collections,
            rider_ids: data.riders,
            offline: data.offline,
        });
    }
});

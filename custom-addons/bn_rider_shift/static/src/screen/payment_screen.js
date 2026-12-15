/** @odoo-module **/

import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";

patch(PaymentScreen.prototype, {
    async validateOrder(isForceValidate) {
        // Check the donation box is still open (offline: on the copy kept on
        // this POS); the collection is closed on the server once the order is
        // saved (pos.order._process_order).
        const order = this.currentOrder;
        const donationBoxData = order?.extra_data?.donation_box;
        if (donationBoxData) {
            const data = await this.pos.bnBoxCheck(donationBoxData);
            if (data.status === "error") {
                this.popup.add(ErrorPopup, {
                    title: _t("Error"),
                    body: data.body,
                });
                return;
            }
        }
        const result = await super.validateOrder(...arguments);
        if (donationBoxData && order.finalized) {
            // this POS will not take the same box again
            this.pos.bnBoxPaidHere(donationBoxData.collection_id);
        }
        return result;
    },
});

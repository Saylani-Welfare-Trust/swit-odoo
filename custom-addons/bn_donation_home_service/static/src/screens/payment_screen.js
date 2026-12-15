/** @odoo-module **/

import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { patch } from "@web/core/utils/patch";

// Donation Home Service settled at the POS: the server marks it Paid when it
// receives the order (also an order saved offline and sent later); the copy
// kept on this POS is updated here so it is not settled twice.
patch(PaymentScreen.prototype, {
    async validateOrder(isForceValidate) {
        const order = this.currentOrder;
        const dhsData = order && order.extra_data && order.extra_data.dhs;
        if (!dhsData || !dhsData.dhs_id) {
            return super.validateOrder(...arguments);
        }
        order.set_source_document(dhsData.record_number);
        const result = await super.validateOrder(...arguments);
        if (order.finalized) {
            this.pos.bnDhsPaidHere(dhsData.dhs_id);
        }
        return result;
    },
});

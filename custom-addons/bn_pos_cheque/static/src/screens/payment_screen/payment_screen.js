/** @odoo-module **/

import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { patch } from "@web/core/utils/patch";

patch(PaymentScreen.prototype, {
    // Settling a bounced cheque gives it back to the donor: the server does
    // it when it saves the return order (online or later, from offline).
    // This POS's copy is updated so the same cheque is not settled twice here.
    async validateOrder(isForceValidate) {
        const order = this.currentOrder;
        const pos_cheque_order_id = order && order.get_pos_cheque_order_id();
        const result = await super.validateOrder(...arguments);
        if (pos_cheque_order_id && order.finalized) {
            this.pos.bnChequeSettledHere(pos_cheque_order_id);
        }
        return result;
    }
});

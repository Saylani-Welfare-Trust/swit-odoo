/** @odoo-module **/

import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { patch } from "@web/core/utils/patch";

// Microfinance security deposits, installments and recoveries paid at the POS.
// The server applies the payment to the loan when it receives the order
// (pos.order._bn_mf_apply): online at once, offline once the order is sent.
// Here the receipt gets the balance left, and the copy of the loan kept on
// this POS is updated, so a second payment offline sees what is left.
patch(PaymentScreen.prototype, {
    async validateOrder(isForceValidate) {
        const order = this.currentOrder;
        const mfData = order && order.extra_data && order.extra_data.microfinance;
        if (!mfData) {
            return super.validateOrder(...arguments);
        }
        order.set_source_document(mfData.record_number);
        const installment = !mfData.security_desposit && (mfData.microfinance_line_ids || []).length;
        if (installment) {
            // Outstanding balance after this payment, shown on the receipt
            const due = mfData.microfinance_line_ids.reduce((sum, l) => sum + (l.remaining_amount || 0), 0);
            mfData.remaining_amount = Math.max(due - this._mfAmount(order), 0);
        }
        const result = await super.validateOrder(...arguments);
        if (order.finalized) {
            this.pos.bnMfPaidHere(mfData, this._mfAmount(order));
        }
        return result;
    },

    /** What the order pays for the loan: its Microfinance lines. */
    _mfAmount(order) {
        return order.bnProgramLines("microfinance").reduce((sum, line) => sum + line.get_price_with_tax(), 0);
    },
});

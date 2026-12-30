/** @odoo-module **/

import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";

patch(PaymentScreen.prototype, {
    // Settling a bounced cheque gives it back to the donor: the server does
    // it when it saves the return order (online or later, from offline).
    // This POS's copy is updated so the same cheque is not settled twice here.
    async validateOrder(isForceValidate) {
        const order = this.currentOrder;
        const pos_cheque_order_id = order && order.get_pos_cheque_order_id();
        const refusal = pos_cheque_order_id && this.bnSettleMethodRefusal(order);
        if (refusal) {
            await this.popup.add(ErrorPopup, { title: _t("Settle Order"), body: refusal });
            return;
        }
        const result = await super.validateOrder(...arguments);
        if (pos_cheque_order_id && order.finalized) {
            this.pos.bnChequeSettledHere(pos_cheque_order_id);
        }
        return result;
    },

    /** A settled cheque is given back by the method(s) that took it, not by cash. */
    bnSettleMethodRefusal(order) {
        const wanted = new Set((order.bn_settle_payments || []).map((p) => p.payment_method_id));
        if (!wanted.size) {
            return false;
        }
        const other = order.get_paymentlines().filter((line) => !wanted.has(line.payment_method.id));
        if (!other.length) {
            return false;
        }
        const names = [...wanted].map((id) => this.pos.payment_methods_by_id[id]?.name).filter(Boolean).join(", ");
        return _t("A bounced cheque is given back by its own payment method (%s), not by %s: no money leaves the till.",
                  names || _t("the cheque"), other.map((line) => line.payment_method.name).join(", "));
    },
});

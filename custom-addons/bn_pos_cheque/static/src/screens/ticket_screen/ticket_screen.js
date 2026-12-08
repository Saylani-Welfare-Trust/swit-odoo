/** @odoo-module **/

import { TicketScreen } from "@point_of_sale/app/screens/ticket_screen/ticket_screen";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";

patch(TicketScreen.prototype, {
    // An order paid by a cheque not cleared yet is given back only by
    // "Settle Order" once the cheque bounces (checked again on the server)
    async onDoRefund() {
        const order = this.getSelectedOrder();
        if (order && order.backendId) {
            // offline: the orders of this shop kept as not refundable
            const refusal = await this.pos.bnChequeRefundRefusal(order.backendId);
            if (refusal) {
                this.popup.add(ErrorPopup, { title: _t("Cheque order"), body: refusal });
                return;
            }
        }
        return super.onDoRefund(...arguments);
    },
});

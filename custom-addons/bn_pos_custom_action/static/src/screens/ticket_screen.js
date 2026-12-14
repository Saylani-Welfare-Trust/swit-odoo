/** @odoo-module **/

import { TicketScreen } from "@point_of_sale/app/screens/ticket_screen/ticket_screen";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";

// No refund from the POS screen: an order is given back from the backend
// (Return Products), approved by the CFO, then paid - so what it paid on its
// programs is undone with it. Refused again on the server.
patch(TicketScreen.prototype, {
    async onDoRefund() {
        this.popup.add(ErrorPopup, {
            title: _t("Refund in the backend"),
            body: _t("Refunds are not made at the Point of Sale. Open the order in the backend " +
                     "(Point of Sale > Orders) and use \"Return Products\": the refund is approved " +
                     "by the CFO, then paid."),
        });
    },
});

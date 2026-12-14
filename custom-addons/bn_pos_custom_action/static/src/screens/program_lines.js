/** @odoo-module **/

import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";
import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";

// Program lines (added by a POS Action for a request) are paid as loaded: the
// numpad cannot change their price, quantity or discount. Backspace removes
// them (with the rest of the program, see Order.removeOrderline).
patch(ProductScreen.prototype, {
    getNumpadButtons() {
        const buttons = super.getNumpadButtons(...arguments);
        if (!this.currentOrder?.get_selected_orderline()?.bnProgramLocked) {
            return buttons;
        }
        return buttons.map((btn) => ({ ...btn, disabled: btn.disabled || btn.value !== "Backspace" }));
    },

    async updateSelectedOrderline({ buffer, key }) {
        const order = this.pos.get_order();
        const line = order?.get_selected_orderline();
        if (line?.bnProgramLocked) {
            this.numberBuffer.reset();
            if (["Backspace", "Delete"].includes(key)) {
                order.removeOrderline(line);
            }
            return;
        }
        return super.updateSelectedOrderline(...arguments);
    },
});

patch(PaymentScreen.prototype, {
    async _isOrderValid(isForceValidate) {
        const error = this.currentOrder.bnProgramError();
        if (error) {
            await this.popup.add(ErrorPopup, { title: _t("Cannot be paid"), body: error });
            return false;
        }
        return super._isOrderValid(...arguments);
    },
});

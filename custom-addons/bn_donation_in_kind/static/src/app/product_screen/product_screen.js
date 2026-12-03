/** @odoo-module **/

import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";
import { patch } from "@web/core/utils/patch";

// A Donation In Kind line is valued by the Valuation Committee, not at the
// counter: its price cannot be typed.
patch(ProductScreen.prototype, {
    getNumpadButtons() {
        const buttons = super.getNumpadButtons(...arguments);
        const order = this.pos.get_order();
        const line = order?.get_selected_orderline?.() || order?.get_orderlines?.().slice(-1)[0];
        if (!line?.product?.is_donation_in_kind) {
            return buttons;
        }
        return buttons.map((button) => (button.value === "price" ? { ...button, disabled: true } : button));
    },
});

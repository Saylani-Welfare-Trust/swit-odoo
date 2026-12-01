/** @odoo-module **/

import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";
import { patch } from "@web/core/utils/patch";

// No negative quantities typed at the counter (refunds go through their own
// approval): the +/- key of the numpad is always disabled. Program modules
// lock more keys for their own orders (bn_welfare, bn_donation_in_kind).
patch(ProductScreen.prototype, {
    getNumpadButtons() {
        return super.getNumpadButtons(...arguments).map((button) =>
            button.value === "-" ? { ...button, disabled: true } : button
        );
    },
});

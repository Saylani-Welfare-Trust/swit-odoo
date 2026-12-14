/** @odoo-module **/

import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";
import { Orderline } from "@point_of_sale/app/store/models";
import { patch } from "@web/core/utils/patch";

// An HOD line keeps its welfare line when the page is refreshed: without it
// the payment screen would take the line as deleted and cancel it.
patch(Orderline.prototype, {
    init_from_JSON(json) {
        super.init_from_JSON(...arguments);
        this.welfare_hod_line_id = json.welfare_hod_line_id || false;
    },

    export_as_JSON() {
        const json = super.export_as_JSON(...arguments);
        json.welfare_hod_line_id = this.welfare_hod_line_id || false;
        return json;
    },
});

// A welfare order can't be edited at the counter, but the cashier may delete
// one of its HOD lines. The deleted lines are cancelled on the request once the
// order is paid (see payment_screen.js).
patch(ProductScreen.prototype, {
    getNumpadButtons() {
        const buttons = super.getNumpadButtons(...arguments);
        const order = this.pos.get_order();
        if (!order?.extra_data?.welfare) {
            return buttons;
        }
        // a welfare order is paid as loaded: no key edits it, except Backspace
        // on an HOD line (deleted in one press)
        const hodLine = order.get_selected_orderline()?.welfare_hod_line_id;
        return buttons.map((btn) => ({ ...btn, disabled: !(hodLine && btn.value === "Backspace") }));
    },

    // Backspace/Delete removes an HOD line in one press (by default the first
    // Backspace only sets the quantity to 0); nothing else edits it
    async updateSelectedOrderline({ buffer, key }) {
        const order = this.pos.get_order();
        const selectedLine = order?.get_selected_orderline();
        if (selectedLine?.welfare_hod_line_id) {
            this.numberBuffer.reset();
            if (["Backspace", "Delete"].includes(key)) {
                order.removeOrderline(selectedLine);
            }
            return;
        }
        return super.updateSelectedOrderline(...arguments);
    },
});

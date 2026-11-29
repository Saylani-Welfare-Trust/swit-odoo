/** @odoo-module */

import { Navbar } from "@point_of_sale/app/navbar/navbar";
import { patch } from "@web/core/utils/patch";

import { CustomClosingPopup } from "../app/closing_popup/custom_closing_popup";

patch(Navbar.prototype, {
    async closeSession() {
        // the orders still on this screen first: else the popup shows totals
        // without them, and the slips no longer match once they are sent
        if (!(await this.pos.push_orders_with_closing_popup())) {
            return;
        }
        const info = await this.pos.getClosePosInfo();
        this.popup.add(CustomClosingPopup, { ...info });
    }
});
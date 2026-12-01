/** @odoo-module */

import { Order } from "@point_of_sale/app/store/models";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";

patch(Order.prototype, {
    export_for_printing() {
        const result = super.export_for_printing();

        return {
            ...result,

            favor: this.favor,
            is_qurbani: this.qurbani || false,
            first_para_halfnama: this.pos.company.first_para_halfnama,
            second_para_halfnama: this.pos.company.second_para_halfnama,
            third_para_halfnama: this.pos.company.third_para_halfnama,

            // the receipt lines with their Qurbani schedule: Odoo prints the
            // order lines in their order, so each receipt line is the order
            // line at its position (not the first line of the same product:
            // two lines of one product at different prices would print alike)
            orderlines: result.orderlines.map((base, index) => {
                const line = this.orderlines[index];
                return {
                    ...base,
                    qurbani_schedule_line: line.qurbani_schedule || null,
                    id: line.id,
                };
            }),
        };
    },

    /**
     * Override export_as_JSON to include custom fields like CNIC and favor
     */
    export_as_JSON() {
        // Get the original JSON
        const json = super.export_as_JSON(...arguments);

        // Include favor if set
        json.favor = this.favor || false;
        json.qurbani = this.qurbani || false;

        return json;
    },

    /**
     * Setter for favor
     */
    set_favor(favor) {
        this.favor = favor;
    },

    /**
     * Getter for favor
     */
    get_favor() {
        return this.favor;
    },

    /**
     * The order books a Qurbani (pos.order.qurbani)
     */
    set_qurbani(qurbani) {
        this.qurbani = qurbani;
    },
});
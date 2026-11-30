/** @odoo-module */

import { Order } from "@point_of_sale/app/store/models";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
const { DateTime } = luxon;

import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";

patch(Order.prototype, {
    export_for_printing() {
        const result = super.export_for_printing();

        return {
            ...result,

            partner: {
                name: this.partner ? this.partner.name : "",
                mobile: this.partner ? this.partner.mobile : "",
                phone: this.partner ? this.partner.phone : "",
                cnic_no: this.partner ? this.partner.cnic_no : "",
            },

            // the shop's Branch (pos.config.analytic_account_id); the cashier's
            // only for a shop that has no Branch yet
            branch_code: this.pos.config.branch_code || this.cashier.branch_code,
            branch_name: this.pos.config.branch_name || this.cashier.branch_name,
            
            receive_voucher: this.receive_voucher || false,
            // the DN #: <branch>-C<counter>-<year>-<receipt number>
            counter: this.pos.config.counter,
            pos_order_seq: this.pos_order_seq,
            extra_data: this.extra_data || {},
        };
    },

    async pay() {
        const order = this.pos.get_order();

        const donor = order.partner ? order.partner : null;

        if (!donor) {
            return this.env.services.popup.add(ErrorPopup, {
                title: _t("Error"),
                body: "Please select a donor first..."
            });
        }
        
        await super.pay();
    },

    get_partner_mobile() {
        const partner = this.partner;
        return partner ? partner.mobile : "";
    },

    get_formatted_date(date) {
        return date
            ? DateTime.fromJSDate(this.date).toFormat("dd-MM-yyyy")
            : "";
    }
});
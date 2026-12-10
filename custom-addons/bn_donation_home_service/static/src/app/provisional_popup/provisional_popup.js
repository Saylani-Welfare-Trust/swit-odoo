/** @odoo-module **/

import { ProvisionalPopup } from "@bn_pos_custom_action/app/provisional_popup/provisional_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";


// Donation Home Service provisional order (action_type 'dhs'): address and
// service charges, then the service is created and its receipt printed.
patch(ProvisionalPopup.prototype, {
    setup() {
        super.setup(...arguments);
        this.state.address = this.props.address || "";
        this.state.service_charges = 0;
        this.state.total = this.state.amount;
    },

    /**
     * The Address and Service Charges rows: shown for a home service (other
     * modules whose action also goes to the donor's address add theirs).
     */
    get showAddressAndCharges() {
        return this.action_type === "dhs";
    },

    updateAddress(event) {
        this.state.address = event.target.value;
    },

    saveServiceCharges(event) {
        this.state.service_charges = parseFloat(event.target.value) || 0;
        this.state.total = this.state.amount + this.state.service_charges;
    },

    async confirmProgram(selectedOrder) {
        if (this.action_type !== "dhs") {
            return super.confirmProgram(...arguments);
        }
        const data = await this.orm.call("donation.home.service", "create_dhs_record", [{
            donor_id: this.donor_id,
            favor: this.favor,
            address: this.state.address,
            service_charges: this.state.service_charges,
            order_lines: this.prepareOrderLines(this.orderLines),
        }]);
        if (data.status === "success") {
            this.notification.add(_t("Operation Successful"), { type: "info" });
            this.cancel();
            this.report.doAction("bn_donation_home_service.report_donation_home_service", [data.id]);
        }
        this.pos.removeOrder(selectedOrder);
        this.pos.add_new_order();
        return true;
    },
});

/** @odoo-module **/

import { ProvisionalPopup } from "@bn_pos_custom_action/app/provisional_popup/provisional_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";
import { dhsPayload } from "../offline/dhs_offline";
import { DonationHomeServiceReceipt, dhsReceiptData } from "../dhs_receipt/dhs_receipt";


// Donation Home Service provisional order (action_type 'dhs'): address and
// service charges, then the service is created and its receipt printed.
// Offline, it is kept on this POS and created when the connection is back;
// the POS prints its provisional receipt (see ../offline/dhs_offline.js).
patch(ProvisionalPopup.prototype, {
    setup() {
        super.setup(...arguments);
        this.printer = useService("printer");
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
        const donor = selectedOrder.get_partner() || this.pos.db.get_partner_by_id(this.donor_id);
        const payload = dhsPayload(this.pos, donor, {
            favor: this.favor,
            address: this.state.address,
            service_charges: this.state.service_charges,
            order_lines: this.prepareOrderLines(this.orderLines),
        });
        let data;
        try {
            data = await this.orm.silent.call("donation.home.service", "create_dhs_record", [payload]);
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            // offline: kept on this POS and created when the connection is back
            this.pos.bnQueueOfflineDhs(payload, donor.name);
            this.notification.add(
                _t("You are offline: the Donation Home Service is saved on this POS (%s) and will be created when the connection is back.",
                    payload.offline_ref),
                { type: "warning" }
            );
            const receipt = dhsReceiptData(this.pos, donor, payload);
            this.cancel();
            this.pos.removeOrder(selectedOrder);
            this.pos.add_new_order();
            // the donor's provisional receipt, printed by the POS: the server is not needed
            await this.printer.print(DonationHomeServiceReceipt, { data: receipt }, { webPrintFallback: true });
            return true;
        }
        if (data.status !== "success") {
            // nothing was created: the popup stays open
            this.notification.add(data.body || _t("The Donation Home Service could not be created."), { type: "danger" });
            return true;
        }
        this.notification.add(_t("Operation Successful"), { type: "info" });
        this.cancel();
        this.pos.removeOrder(selectedOrder);
        this.pos.add_new_order();
        this.report.doAction("bn_donation_home_service.report_donation_home_service", [data.id]);
        return true;
    },
});

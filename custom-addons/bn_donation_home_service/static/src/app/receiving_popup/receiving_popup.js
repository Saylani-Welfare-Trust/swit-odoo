/** @odoo-module **/

import { ReceivingPopup } from "@bn_pos_custom_action/app/receiving_popup/receiving_popup";
import { getConfiguredProduct } from "@bn_pos_custom_action/app/utils/configured_product";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { programLine, programLoaded, registerProgram } from "@bn_pos_custom_action/models/order";

registerProgram("dhs");


// Settling a Donation Home Service (action_type 'dhs'): its lines and service
// charges come into the order, its donor becomes the customer. Works offline
// (see ../offline/dhs_offline.js); the server marks it Paid with the order.
patch(ReceivingPopup.prototype, {
    async confirmProgram(selectedOrder) {
        if (this.action_type !== "dhs") {
            return super.confirmProgram(...arguments);
        }
        if (programLoaded(this, selectedOrder, "dhs")) {
            return true;
        }
        try {
            // from the server, else (offline) from the copy kept on this POS
            const { request: record, offline } = await this.pos.bnDhsFindRequest(this.state.record_number);
            if (!record) {
                if (offline) {
                    this.notification.add(
                        _t("No Donation Home Service %s on this POS (offline): it can be settled once the connection is back.",
                            this.state.record_number),
                        { type: "warning" });
                    return true;
                }
                this.handleRecordNotFound();
                return true;
            }
            if (record.state !== "gate_in") {
                this.notification.add(
                    record.state === "paid" ? _t("This Donation Home Service is already paid.") : _t("Unauthorized Provisional Order State"),
                    { type: "warning" });
                return true;
            }
            selectedOrder.set_receive_voucher(true);
            await this.addDHSLines(record, selectedOrder);
            this.addExtraOrderData(selectedOrder, record);
            await this.setRecordPartner([record.donor_id], selectedOrder);
            this._closeConfirmed();
        } catch (error) {
            this.handleProcessingError(error);
        }
        return true;
    },

    async addDHSLines(record, selectedOrder) {
        if (!record.lines?.length) {
            this.notification.add("No products configured for this donation home service", { type: "warning" });
            return;
        }
        let added = 0;
        for (const line of record.lines) {
            // the donation lines: as the donor gives them (the cashier may change them)
            if (line.product_id && this.addRecordProduct(line.product_id, line.quantity, line.amount, selectedOrder, "dhs", { edit: true })) {
                added++;
            }
        }
        if (record.service_charges && parseFloat(record.service_charges) > 0) {
            const product = await getConfiguredProduct(this, this.pos.company.donation_home_service_product);
            if (!product) {
                return;
            }
            selectedOrder.add_product(product, programLine("dhs", { quantity: 1, price_extra: record.service_charges }));
            added++;
        }
        this.notifyProductAdditionResult(added);
    },

    addExtraOrderData(selectedOrder, record, lineIds = null) {
        super.addExtraOrderData(...arguments);
        if (this.action_type === "dhs") {
            selectedOrder.extra_data.dhs = {
                record_number: record.name,
                dhs_state: record.state,
                dhs_id: record.id,
                scan_timestamp: new Date().toISOString(),
            };
        }
    },
});

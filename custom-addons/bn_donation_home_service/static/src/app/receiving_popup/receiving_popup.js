/** @odoo-module **/

import { ReceivingPopup } from "@bn_pos_custom_action/app/receiving_popup/receiving_popup";
import { getConfiguredProduct } from "@bn_pos_custom_action/app/utils/configured_product";
import { patch } from "@web/core/utils/patch";


// Settling a Donation Home Service (action_type 'dhs'): its lines and service
// charges come into the order, its donor becomes the customer.
patch(ReceivingPopup.prototype, {
    async confirmProgram(selectedOrder) {
        if (this.action_type !== "dhs") {
            return super.confirmProgram(...arguments);
        }
        selectedOrder.set_receive_voucher(true);
        try {
            const records = await this.orm.searchRead(
                "donation.home.service",
                [["name", "=", this.state.record_number]],
                ["name", "state", "donor_id", "service_charges", "donation_home_service_line_ids"],
                { limit: 1 }
            );
            if (!records.length) {
                this.handleRecordNotFound();
                return true;
            }
            const record = records[0];
            if (record.state !== "gate_in") {
                this.notification.add("Unauthorized Provisional Order State", { type: "warning" });
                return true;
            }
            await this.addDHSLines(record, selectedOrder);
            this.addExtraOrderData(selectedOrder, record);
            await this.setRecordPartner(record.donor_id, selectedOrder);
            this._closeConfirmed();
        } catch (error) {
            this.handleProcessingError(error);
        }
        return true;
    },

    async addDHSLines(record, selectedOrder) {
        if (!record.donation_home_service_line_ids?.length) {
            this.notification.add("No products configured for this donation home service", { type: "warning" });
            return;
        }
        const lines = await this.orm.searchRead(
            "donation.home.service.line",
            [["id", "in", record.donation_home_service_line_ids]],
            ["product_id", "quantity", "amount"]
        );
        let added = 0;
        for (const line of lines) {
            if (line.product_id && this.addRecordProduct(line.product_id[0], line.quantity, line.amount, selectedOrder)) {
                added++;
            }
        }
        if (record.service_charges && parseFloat(record.service_charges) > 0) {
            const product = await getConfiguredProduct(this, this.pos.company.donation_home_service_product);
            if (!product) {
                return;
            }
            selectedOrder.add_product(product, { quantity: 1, price_extra: record.service_charges });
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

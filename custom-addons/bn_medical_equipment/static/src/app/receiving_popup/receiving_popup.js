/** @odoo-module **/

import { ReceivingPopup } from "@bn_pos_custom_action/app/receiving_popup/receiving_popup";
import { getConfiguredProduct } from "@bn_pos_custom_action/app/utils/configured_product";
import { programLine, programLoaded, registerProgram } from "@bn_pos_custom_action/models/order";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";

registerProgram("medical_equipment");

// requests that can be settled at the POS
const SETTLE_STATES = ["sd_received", "refund", "donate"];

// Settling a Medical Equipment request (action_type 'me'): its equipment, its
// security deposit refund, or the deposit donated; its donee is the customer.
patch(ReceivingPopup.prototype, {
    async confirmProgram(selectedOrder) {
        if (this.action_type !== "me") {
            return super.confirmProgram(...arguments);
        }
        if (programLoaded(this, selectedOrder, "medical_equipment")) {
            return true;
        }
        selectedOrder.set_receive_voucher(true);
        try {
            // from the server, or offline from the copy kept on this POS
            const { request: record, offline } = await this.pos.bnMeFindRequest(this.state.record_number);
            if (!record) {
                if (offline) {
                    this.notification.add(
                        "Record not found on this POS (offline): it can be settled once the connection is back.",
                        { type: "warning" });
                } else {
                    this.handleRecordNotFound();
                }
                return true;
            }
            if (!SETTLE_STATES.includes(record.state)) {
                this.notification.add("Unauthorized Provisional Order State", { type: "warning" });
                return true;
            }
            const lineIds = await this.addEquipmentLines(record, selectedOrder);
            if (!lineIds) {
                return true;
            }
            this.addExtraOrderData(selectedOrder, record, lineIds);
            await this.setRecordPartner(record.donee_id && [record.donee_id], selectedOrder);
            this._closeConfirmed();
        } catch (error) {
            this.handleProcessingError(error);
        }
        return true;
    },

    /**
     * The request's lines into the order; returns the ids of the lines added
     * (none for a donated deposit: one amount for the whole request), or
     * null when nothing can be settled.
     */
    async addEquipmentLines(record, selectedOrder) {
        const lines = record.lines || [];
        if (!lines.length) {
            this.notification.add("No products configured for this equipment", { type: "warning" });
            return null;
        }
        const productName = this.pos.company.medical_equipment_security_depsoit_product;
        if (record.state === "donate") {
            if (!record.remaining_amount || record.remaining_amount <= 0) {
                this.popup.add(ErrorPopup, { title: _t("Error"), body: _t("Amount is already paid.") });
                this.notifyProductAdditionResult(0);
                return null;
            }
            const product = await getConfiguredProduct(this, productName);
            if (product) {
                selectedOrder.add_product(product, programLine("medical_equipment", { quantity: -1, price_extra: record.remaining_amount }));
            }
            this.notifyProductAdditionResult(product ? 1 : 0);
            return product ? [] : null;
        }
        const addedLineIds = [];
        for (const line of lines) {
            if (!line.product_id) {
                continue;
            }
            let added;
            if (record.state === "refund") {
                // the security deposit goes back to the donee
                const product = await getConfiguredProduct(this, productName);
                if (product) {
                    selectedOrder.add_product(product, programLine("medical_equipment", { quantity: -line.quantity, price_extra: line.security_deposit }));
                }
                added = Boolean(product);
            } else {
                added = this.addRecordProduct(line.product_id, line.quantity, line.security_deposit, selectedOrder, "medical_equipment");
                const orderline = added && selectedOrder.get_selected_orderline();
                if (orderline) {
                    // delivered from the Medical Equipment location when the request is
                    // validated: not from this POS's stock (bn_stock_location stock guard)
                    orderline.bn_stock_elsewhere = true;
                }
            }
            if (added) {
                addedLineIds.push({ id: line.id });
            }
        }
        this.notifyProductAdditionResult(addedLineIds.length);
        return addedLineIds.length ? addedLineIds : null;
    },

    addExtraOrderData(selectedOrder, record, lineIds = null) {
        super.addExtraOrderData(...arguments);
        if (this.action_type === "me") {
            selectedOrder.extra_data.medical_equipment = {
                record_number: record.name,
                equipment_state: record.state,
                equipment_id: record.id,
                equipment_line_ids: lineIds || [],
                scan_timestamp: new Date().toISOString(),
            };
        }
    },
});

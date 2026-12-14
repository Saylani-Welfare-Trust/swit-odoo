/** @odoo-module **/

import { useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { usePos } from "@point_of_sale/app/store/pos_hook";

import { AbstractAwaitablePopup } from "@point_of_sale/app/popup/abstract_awaitable_popup";
import { programLine } from "@bn_pos_custom_action/models/order";

/**
 * The receiving popup of the Actions menu: a record number, then Confirm.
 * Each program module handles its own action_type with its own patch
 * (confirmProgram, addExtraOrderData): bn_donation_home_service 'dhs',
 * bn_medical_equipment 'me', bn_qurbani 'qb', bn_microfinance 'mf' /
 * 'mf recovery', bn_welfare 'wf' / 'wf_return'.
 */
export class ReceivingPopup extends AbstractAwaitablePopup {
    static template = "bn_pos_custom_action.ReceivingPopup";

    setup() {
        this.pos = usePos();
        this.orm = useService("orm");
        this.popup = useService("popup");
        this.report = useService("report");
        this.notification = useService("notification");
        // Own the numpad buffer while open, so stray keystrokes can't edit the order line underneath
        useService("number_buffer").use();

        this.title = this.props.title || "Receive Order Details";
        this.action_type = this.props.action_type;
        this.placeholder = this.props.placeholder;

        this.state = useState({
            record_number: "",
        });
    }

    updateRecordNumber(event) {
        this.state.record_number = event.target.value;
    }

    canCancel() {
        return true;
    }

    async cancel() {
        if (this.canCancel()) {
            super.cancel();
        }
    }

    /**
     * Hook for the program modules: handle their own action_type and return
     * true, or return super.
     */
    async confirmProgram(selectedOrder) {
        return false;
    }

    /**
     * Close the popup as confirmed. Patches cannot reach
     * AbstractAwaitablePopup.confirm through super, so they call this.
     */
    _closeConfirmed() {
        return super.confirm();
    }

    async confirm() {
        if (!this.state.record_number) {
            this.notification.add("Please Enter a Number", { type: "info" });
            return;
        }
        await this.confirmProgram(this.pos.get_order());
    }

    handleRecordNotFound() {
        this.notification.add("Record not found", { type: "warning" });
        return null;
    }

    handleProcessingError(error) {
        console.error("Error processing:", error);
        this.notification.add("Error processing record", { type: "danger" });
        return null;
    }

    /**
     * Add a POS product line from a record line: its own price, else the price
     * given by the record (``price``).
     */
    /**
     * A record line into the order, at the product's price (else the
     * record's); tagged as a line of the program ``programKey`` when given
     * (``flags``: see programLine).
     */
    addRecordProduct(productId, quantity, price, selectedOrder, programKey = false, flags = {}) {
        const product = this.pos.db.get_product_by_id(productId);
        if (!product) {
            console.error("Product not found in POS database:", productId);
            return false;
        }
        const options = product.lst_price > 0
            ? { quantity: quantity || 1 }
            : { quantity: quantity || 1, price_extra: price || product.lst_price };
        selectedOrder.add_product(product, programKey ? programLine(programKey, options, flags) : options);
        return true;
    }

    notifyProductAdditionResult(addedProductsCount) {
        if (addedProductsCount > 0) {
            this.notification.add(`Added ${addedProductsCount} products from record`, { type: "success" });
        } else {
            console.error("No products could be added from lines");
            this.notification.add("No products found in record", { type: "warning" });
        }
    }

    /**
     * Set the record's donor / donee (a [id, name] pair) as the order's customer.
     */
    async setRecordPartner(partnerField, selectedOrder) {
        if (!partnerField || !partnerField[0]) {
            return;
        }
        const partner = await this.getOrLoadPartner(partnerField[0]);
        if (partner) {
            this.assignPartnerToOrder(partner, selectedOrder);
        } else {
            console.warn("Partner not found in POS database:", partnerField[0]);
        }
    }

    async getOrLoadPartner(partnerId) {
        return this.pos.db.get_partner_by_id(partnerId) || (await this.loadPartnerFromServer(partnerId));
    }

    async loadPartnerFromServer(partnerId) {
        const partnerData = await this.orm.searchRead(
            "res.partner",
            [["id", "=", partnerId]],
            ["name", "email", "phone", "street", "city"],
            { limit: 1 }
        );
        if (partnerData && partnerData.length > 0) {
            this.pos.db.add_partners([partnerData[0]]);
            return this.pos.db.get_partner_by_id(partnerId);
        }
        return null;
    }

    assignPartnerToOrder(partner, selectedOrder) {
        selectedOrder.set_partner(partner);
        this.notification.add(`Customer set to: ${partner.name}`, { type: "info" });
    }

    /**
     * The order's data for the server (order.extra_data): each program module
     * adds its own key.
     */
    addExtraOrderData(selectedOrder, record, lineIds = null) {
        if (!selectedOrder.extra_data) {
            selectedOrder.extra_data = {};
        }
    }
}

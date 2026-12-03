/** @odoo-module **/

import { useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { usePos } from "@point_of_sale/app/store/pos_hook";

import { AbstractAwaitablePopup } from "@point_of_sale/app/popup/abstract_awaitable_popup";


/**
 * The provisional popup of the Actions menu: the donor and amount of the order,
 * then Confirm. Each program module handles its own action_type
 * (bn_donation_home_service 'dhs', bn_direct_deposit 'dd', bn_medical_equipment
 * 'me', bn_microfinance 'mf') with its own patch: confirmProgram, and its own
 * rows in the template.
 */
export class ProvisionalPopup extends AbstractAwaitablePopup {
    static template = "bn_pos_custom_action.ProvisionalPopup";

    setup() {
        this.pos = usePos();
        this.orm = useService("orm");
        this.popup = useService("popup");
        this.report = useService("report");
        this.notification = useService("notification");
        // Own the numpad buffer while open, so stray keystrokes can't edit the order line underneath
        useService("number_buffer").use();

        this.title = this.props.title || "Provisional Order Details";
        this.donor_id = this.props.donor_id;
        this.donor_name = this.props.donor_name;
        this.orderLines = this.props.orderLines;
        this.favor = this.props.favor;
        this.action_type = this.props.action_type;

        this.state = useState({
            amount: parseFloat(this.props.amount) || 0,
            // true while Confirm runs: a second click is ignored (no duplicate records)
            is_processing: false,
        });
    }

    prepareOrderLines(orderLines) {
        return orderLines.map((line) => ({
            product_id: line.product.id,
            quantity: line.quantity,
            price: line.price,
            remarks: line.customerNote,
        }));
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
     * True when a program module shows its own body for this action_type
     * instead of the donor / amount summary.
     */
    get hasProgramBody() {
        return false;
    }

    async confirm() {
        if (this.state.is_processing) {
            return;
        }
        this.state.is_processing = true;
        try {
            await this.confirmProgram(this.pos.get_order());
        } finally {
            this.state.is_processing = false;
        }
    }

    /**
     * Get partner from POS DB or load from server
     */
    async getOrLoadPartner(partnerId) {
        return this.pos.db.get_partner_by_id(partnerId) || (await this.loadPartnerFromServer(partnerId));
    }

    /**
     * Load partner data from server
     */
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

    /**
     * Assign partner to order
     */
    assignPartnerToOrder(partner, selectedOrder) {
        selectedOrder.set_partner(partner);
        this.notification.add(`Customer set to: ${partner.name}`, { type: "info" });
    }
}

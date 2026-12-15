/** @odoo-module **/

import { ProvisionalPopup } from "@bn_pos_custom_action/app/provisional_popup/provisional_popup";
import { getConfiguredProduct } from "@bn_pos_custom_action/app/utils/configured_product";
import { programLine, programLoaded } from "@bn_pos_custom_action/models/order";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";

// as SD_STATES in models/medical_equipment_pos.py
const SD_STATES = ["cfo_approval", "approved"];


// Medical Equipment security deposit (action_type 'me'): the request no.,
// then its security deposit is added to the order.
patch(ProvisionalPopup.prototype, {
    setup() {
        super.setup(...arguments);
        this.state.medical_equipment_request_no = "";
    },

    get hasProgramBody() {
        return this.action_type === "me" || super.hasProgramBody;
    },

    updateMedicalEquipmentRequestNo(event) {
        this.state.medical_equipment_request_no = event.target.value;
    },

    /**
     * Direct Deposit of an order loaded from a Medical Equipment request
     */
    getSourceRequest(extraData) {
        const me = extraData.medical_equipment;
        const meRequestNo = me && (me.record_number || me.medical_equipment_request_no);
        if (meRequestNo) {
            return { source_request_type: "Medical Equipment", source_request_no: meRequestNo, amount: me.amount };
        }
        return super.getSourceRequest(...arguments);
    },

    async confirmProgram(selectedOrder) {
        if (this.action_type !== "me") {
            return super.confirmProgram(...arguments);
        }
        await this.confirmSecurityDeposit(selectedOrder);
        return true;
    },

    /**
     * The request's security deposit into the order. The request comes from
     * the server, or offline from the copy kept on this POS; the deposit is
     * recorded by the server when it receives the order.
     */
    async confirmSecurityDeposit(selectedOrder) {
        const number = (this.state.medical_equipment_request_no || "").trim();
        if (!number) {
            this.notification.add("Please enter a Medical Equipment Request No.", { type: "warning" });
            return;
        }
        if (programLoaded(this, selectedOrder, "medical_equipment")) {
            return;
        }
        let found;
        try {
            found = await this.pos.bnMeFindRequest(number);
        } catch (error) {
            console.error("Medical Equipment request lookup:", error);
            this.notification.add(_t("Error processing record"), { type: "danger" });
            return;
        }
        const request = found.request;
        if (!request) {
            this.popup.add(ErrorPopup, {
                title: _t("Error"),
                body: found.offline
                    ? _t("No request %s on this POS (offline): it can be paid once the connection is back.", number)
                    : _t("No request found against entered number."),
            });
            return;
        }
        const deposit = request.deposit;
        if (deposit && deposit.state === "paid") {
            this.notification.add(_t("Security deposit already paid"), { type: "info" });
            this.cancel();
            return;
        }
        if (deposit && deposit.state === "pending") {
            this.popup.add(ErrorPopup, {
                title: _t("Error"),
                body: _t("The security deposit of %s waits for its cheque to clear.", request.name),
            });
            return;
        }
        if (!SD_STATES.includes(request.state)) {
            this.popup.add(ErrorPopup, {
                title: _t("Error"),
                body: _t("The security deposit of %s is taken once it is approved (CFO Approval); it is now %s.",
                    request.name, request.state_label || request.state),
            });
            return;
        }
        const product = await getConfiguredProduct(this, this.pos.company.medical_equipment_security_depsoit_product);
        if (!product) {
            return;
        }
        this.notification.add(_t("Security deposit will be created upon payment"), { type: "info" });
        if (request.donee_id) {
            const partner = await this.getOrLoadPartner(request.donee_id);
            if (partner) {
                this.assignPartnerToOrder(partner, selectedOrder);
            }
        }
        if (!selectedOrder.extra_data) {
            selectedOrder.extra_data = {};
        }
        selectedOrder.extra_data.medical_equipment = {
            medical_equipment_request_no: request.name,
            medical_equipment_id: request.id,
            security_deposit_id: (deposit && deposit.id) || null,
            amount: request.total_amount,
            security_desposit: true,
        };
        // one line for the whole deposit of the request
        selectedOrder.add_product(product, programLine("medical_equipment", { quantity: 1, price_extra: request.total_amount }));
        selectedOrder.set_receive_voucher(true);
        this.cancel();
    },
});

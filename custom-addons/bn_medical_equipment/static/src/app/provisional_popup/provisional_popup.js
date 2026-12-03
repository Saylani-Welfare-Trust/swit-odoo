/** @odoo-module **/

import { ProvisionalPopup } from "@bn_pos_custom_action/app/provisional_popup/provisional_popup";
import { getConfiguredProduct } from "@bn_pos_custom_action/app/utils/configured_product";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";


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

    async confirmSecurityDeposit(selectedOrder) {
        if (!this.state.medical_equipment_request_no) {
            this.notification.add("Please enter a Medical Equipment Request No.", { type: "warning" });
            return;
        }
        const payload = {
            medical_equipment_request_no: this.state.medical_equipment_request_no,
            amount: this.state.amount,
            security_desposit: true,
        };
        if (!selectedOrder.extra_data) {
            selectedOrder.extra_data = {};
        }
        selectedOrder.extra_data.medical_equipment = payload;

        const data = await this.orm.call("medical.security.deposit", "get_medical_equipment_security_deposit", [payload]);
        if (data.status === "error") {
            this.popup.add(ErrorPopup, { title: _t("Error"), body: data.body });
            return;
        }
        if (data.status !== "success") {
            return;
        }
        payload.security_deposit_id = data.deposit_id || null;
        payload.medical_equipment_id = data.id;
        payload.amount = data.amount;

        const requests = await this.orm.searchRead("medical.equipment", [["id", "=", data.id]], ["state"], { limit: 1 });
        if (!requests.length) {
            this.popup.add(ErrorPopup, { title: _t("Error"), body: _t("Medical Equipment Request not found.") });
            return;
        }
        if (requests[0].state !== "cfo_approval") {
            this.popup.add(ErrorPopup, {
                title: _t("Error"),
                body: _t("Medical Equipment Request is not in CFO Approval state (current: %s).", requests[0].state),
            });
            return;
        }
        if (data.state === "paid") {
            this.notification.add(_t("Security deposit already paid"), { type: "info" });
            this.cancel();
            return;
        }
        if (data.deposit_exists) {
            this.notification.add(_t("Existing deposit found"), { type: "info" });
            this.cancel();
            return;
        }
        this.notification.add(_t("Security deposit will be created upon payment"), { type: "info" });

        if (data.donee_id) {
            const partner = await this.getOrLoadPartner(data.donee_id);
            if (partner) {
                this.assignPartnerToOrder(partner, selectedOrder);
            }
        }
        const product = await getConfiguredProduct(this, this.pos.company.medical_equipment_security_depsoit_product);
        if (!product) {
            return;
        }
        selectedOrder.add_product(product, { quantity: data.quantity, price_extra: data.amount });
        selectedOrder.set_receive_voucher(true);
        this.cancel();
    },
});

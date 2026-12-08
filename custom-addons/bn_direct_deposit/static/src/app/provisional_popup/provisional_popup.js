/** @odoo-module **/

import { ProvisionalPopup } from "@bn_pos_custom_action/app/provisional_popup/provisional_popup";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";
import { ddPayload } from "../offline/dd_offline";


// Direct Deposit (action_type 'dd'): transaction reference, deposit bank, and
// the program request the order was loaded from (its request no.).
patch(ProvisionalPopup.prototype, {
    setup() {
        super.setup(...arguments);
        Object.assign(this.state, {
            transaction_ref: this.props.transaction_ref || "",
            selected_bank_id: false,
            transfer_to_dhs: false,
            source_request_type: false,
            source_request_no: false,
        });
        if (this.action_type === "dd") {
            const extraData = this.pos.get_order()?.extra_data;
            const source = extraData && this.getSourceRequest(extraData);
            if (source) {
                Object.assign(this.state, source);
                if (source.amount) {
                    this.state.amount = parseFloat(source.amount) || this.state.amount;
                }
            }
        }
    },

    get showAddressAndCharges() {
        return this.action_type === "dd" || super.showAddressAndCharges;
    },

    /**
     * The program request the order was loaded from (order.extra_data):
     * {source_request_type, source_request_no, amount?, ...}, or null. Program
     * modules that load requests into the order add theirs.
     */
    getSourceRequest(extraData) {
        const mf = extraData.microfinance;
        const mfRequestNo = mf && (mf.record_number || mf.microfinance_request_no);
        if (mfRequestNo) {
            return { source_request_type: "Microfinance", source_request_no: mfRequestNo, amount: mf.amount };
        }
        // a Donation Home Service loaded on the order: the deposit pays it (marked Paid once cleared)
        const dhsRequestNo = extraData.dhs && extraData.dhs.record_number;
        if (dhsRequestNo) {
            return { source_request_type: "Donation Home Service", source_request_no: dhsRequestNo };
        }
        return null;
    },

    updateTransactionRef(event) {
        this.state.transaction_ref = event.target.value;
    },

    onBankChange(ev) {
        this.state.selected_bank_id = parseInt(ev.target.value) || null;
    },

    updateTransferToDHS(event) {
        this.state.transfer_to_dhs = event.target.checked;
    },

    /**
     * Extra values of the deposit for the program of its source request
     * (e.g. the welfare lines it pays).
     */
    getSourceRequestPayload() {
        return {};
    },

    async confirmProgram(selectedOrder) {
        if (this.action_type !== "dd") {
            return super.confirmProgram(...arguments);
        }
        if (!(this.state.transaction_ref || "").trim()) {
            this.notification.add(_t("Transaction Reference is mandatory for Direct Deposit."), { type: "warning" });
            return true;
        }
        const donor = this.pos.get_order()?.get_partner() || { id: this.donor_id };
        const payload = ddPayload(this.pos, donor, {
            favor: this.favor,
            bank_id: this.state.selected_bank_id,
            transaction_ref: this.state.transaction_ref,
            service_charges: this.state.service_charges,
            order_lines: this.prepareOrderLines(this.orderLines),
            user_id: this.pos.user ? this.pos.user.id : false,
            // the request it pays: no new Home Service from it
            transfer_to_dhs: this.state.source_request_type !== "Donation Home Service" && this.state.transfer_to_dhs,
            address: this.state.address,
            source_request_type: this.state.source_request_type,
            source_request_no: this.state.source_request_no,
            ...this.getSourceRequestPayload(),
        });
        let data;
        try {
            data = await this.orm.silent.call("direct.deposit", "create_dd_record", [payload]);
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const ref = payload.transaction_ref.trim().toUpperCase();
            if (this.pos.bnOfflineDd().some((q) => (q.payload.transaction_ref || "").trim().toUpperCase() === ref)) {
                this.popup.add(ErrorPopup, {
                    title: _t("Error"),
                    body: _t("This Transaction Reference (%s) is already used by a Direct Deposit saved offline on this POS.",
                        payload.transaction_ref),
                });
                return true;
            }
            // offline: kept on this POS, recorded when the connection is back
            this.pos.bnQueueOfflineDd(payload, donor.name || this.props.donor_name || "");
            this.notification.add(
                _t("No connection: the Direct Deposit (%s) is saved on this POS and recorded when the connection is back.",
                    payload.offline_ref),
                { type: "warning", sticky: true }
            );
            this.cancel();
            this.pos.removeOrder(selectedOrder);
            this.pos.add_new_order();
            return true;
        }
        if (data.status === "error") {
            // the order is kept: the cashier fixes the reference and confirms again
            this.popup.add(ErrorPopup, { title: _t("Error"), body: data.body });
            return true;
        }
        if (data.status === "success") {
            this.notification.add(_t("Operation Successful"), { type: "info" });
            this.cancel();
        }
        this.pos.removeOrder(selectedOrder);
        this.pos.add_new_order();
        return true;
    },
});

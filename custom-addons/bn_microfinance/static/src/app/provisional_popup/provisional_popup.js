/** @odoo-module */

import { ProvisionalPopup } from "@bn_pos_custom_action/app/provisional_popup/provisional_popup";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { programLine, programLoaded } from "@bn_pos_custom_action/models/order";


// Microfinance security deposit (action_type 'mf').
patch(ProvisionalPopup.prototype, {
    setup() {
        super.setup(...arguments);
        this.state.microfinance_request_no = '';
    },

    get hasProgramBody() {
        return this.action_type === 'mf' || super.hasProgramBody;
    },

    updateMicrofinanceRequestNo(event) {
        this.state.microfinance_request_no = event.target.value;
    },

    async confirmProgram(selectedOrder) {
        if (this.action_type !== 'mf') {
            return super.confirmProgram(...arguments);
        }
        await this.confirmMicrofinanceSecurityDeposit(selectedOrder);
        return true;
    },

    async confirmMicrofinanceSecurityDeposit(selectedOrder) {
        if (programLoaded(this, selectedOrder, "microfinance")) {
            return;
        }
        if (!this.state.microfinance_request_no) {
            this.notification.add(
                "Please enter a Microfinance Request No.",
                { type: 'warning' }
            );
            return;
        }

        // the loan: from the server, or offline from this POS
        const { loan, offline } = await this.pos.bnMfFindLoan(this.state.microfinance_request_no);
        if (!loan) {
            this.popup.add(ErrorPopup, {
                title: _t("Error"),
                body: offline
                    ? _t("Microfinance request not found on this POS (offline): the deposit can be taken once the connection is back.")
                    : _t("No request found against enter number."),
            });
            return;
        }
        const deposit = loan.deposit || false;
        if (deposit && deposit.state === 'paid') {
            this.notification.add(_t("Security deposit already paid"), { type: "info" });
            this.cancel();
            return;
        }
        const amount = deposit ? deposit.amount : loan.security_deposit;
        const payload = {
            microfinance_request_no: loan.name,
            record_number: loan.name,
            microfinance_id: loan.id,
            security_deposit_id: deposit ? deposit.id : null,
            amount,
            security_desposit: true,
        };

        const productName = this.pos.company.microfinance_security_depsoit_product;
        const product = this.pos.bnMfProduct("microfinance_security_depsoit_product");
        if (!product) {
            this.popup.add(ErrorPopup, {
                title: _t("Error"),
                body: _t(`${productName} product not loaded in POS session.`),
            });
            return;
        }
        this.notification.add(
            deposit ? _t("Existing deposit found") : _t("Security deposit will be created upon payment"),
            { type: "info" }
        );

        // Set customer from donee_id
        if (loan.donee_id) {
            const partner = await this.getOrLoadPartner(loan.donee_id);
            if (partner) {
                this.assignPartnerToOrder(partner, selectedOrder);
            }
        }

        if (!selectedOrder.extra_data) {
            selectedOrder.extra_data = {};
        }
        selectedOrder.extra_data.microfinance = payload;

        selectedOrder.add_product(product, programLine("microfinance", { quantity: 1, price_extra: amount }));
        selectedOrder.set_receive_voucher(true);

        this.cancel();
    },
});

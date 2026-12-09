/** @odoo-module **/

import { useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { usePos } from "@point_of_sale/app/store/pos_hook";

import { AbstractAwaitablePopup } from "@point_of_sale/app/popup/abstract_awaitable_popup";

import {_t} from "@web/core/l10n/translation";


export class PaymentPopup extends AbstractAwaitablePopup {
    static template = "bn_pos_payment_method.PaymentPopup";

    setup() {
        this.pos = usePos();
        this.orm = useService("orm");
        this.popup = useService("popup");
        this.report = useService("report");
        this.notification = useService("notification");
        
        this.title = `${this.props.title} Details` || "Payment Details";
        
        this.label = `${this.props.label} Number`;
        this.is_bank = this.props.is_bank;

        // A cheque return ("Settle Order" in POS Cheques) hands back the
        // bounced cheque itself: start from its details
        const returnCheque = (this.is_bank && this.pos.get_order().get_return_cheque()) || {};

        this.state = useState({
            bank_name: this.props.bank_name || returnCheque.bank_name || "",
            number: this.props.number || returnCheque.cheque_number || "",
            date: this.props.date || returnCheque.cheque_date || "",
            banks: [],
            selected_bank_id: null,
        });

        this.loadBanks();

        // Today's date
        const today = new Date();

        // Calculate 6 months ago (minimum allowed date)
        const sixMonthsAgo = new Date();
        sixMonthsAgo.setMonth(today.getMonth() - 6);

        // Max date should be last day of the current year
        const endOfYear = new Date(today.getFullYear(), 11, 31);

        // Convert to YYYY-MM-DD
        this.minDate = sixMonthsAgo.toISOString().split("T")[0];
        this.maxDate = endOfYear.toISOString().split("T")[0];
    }

    async loadBanks() {
        // shown at once from this POS, then refreshed from the server when it can be reached
        this.state.banks = this.pos.bnChequeBanks();
        const banks = await this.pos.bnRefreshChequeBanks();
        this.state.banks = banks;
        if (!banks.length) {
            this.notification.add(
                _t("No bank list on this POS yet: it is loaded once the connection is back."),
                { type: "danger" }
            );
        }
    }

    // updateBankName(event) {
    //     this.state.bank_name = event.target.value;
    // }

    updateBank(event) {
        const bankId = parseInt(event.target.value);
        const bank = this.state.banks.find(b => b.id === bankId);

        this.state.selected_bank_id = bankId;
        this.state.bank_name = bank ? bank.name : "";
    }
    
    updateNumber(event) {
        this.state.number = event.target.value;
    }

    updateDate(event) {
        this.state.date = event.target.value;
    }

    canCancel() {
        return true;
    }

    async cancel() {
        if (this.canCancel()) {
            super.cancel();
        }
    }

    async confirm() {
        // Validation: all visible fields must be filled
        if (this.is_bank) {
            if (!this.state.bank_name || !this.state.number || !this.state.date) {
                this.notification.add(_t("Please fill Bank Name, Cheque Number, and Date."), { type: "danger" });
                return;
            }
        } else {
            if (!this.state.number || !this.state.date) {
                this.notification.add(_t("Please fill QR Code Number and Date."), { type: "danger" });
                return;
            }
        }

        this.pos.addedOtherInfo = true;
        const selectedOrder = this.pos.get_order();
        if (this.is_bank) {
            selectedOrder.set_bank_name(this.state.bank_name);
            selectedOrder.set_cheque_number(this.state.number);
            selectedOrder.set_cheque_date(this.state.date);
        } else {
            selectedOrder.set_qr_code(this.state.number);
            selectedOrder.set_cheque_date(this.state.date);
        }
        this.props.close();
    }

    close() {
        this.props.close();
    }
}
/** @odoo-module */

import { ReceivingPopup } from "@bn_pos_custom_action/app/receiving_popup/receiving_popup";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { programLine, programLoaded, registerProgram } from "@bn_pos_custom_action/models/order";

registerProgram("microfinance");


// Microfinance installments (action_type 'mf') and recovery ('mf recovery').
patch(ReceivingPopup.prototype, {
    async confirmProgram(selectedOrder) {
        if (['mf', 'mf recovery'].includes(this.action_type) && programLoaded(this, selectedOrder, "microfinance")) {
            return true;
        }
        if (this.action_type === 'mf') {
            selectedOrder.set_receive_voucher(true);
            await this.processMicrofinanceRecord(selectedOrder);
            return true;
        }
        if (this.action_type === 'mf recovery') {
            selectedOrder.set_receive_voucher(true);
            await this.processMicrofinanceRecoveryRecord(selectedOrder);
            return true;
        }
        return super.confirmProgram(...arguments);
    },

    /** The loan typed in: from the server, or offline from this POS. */
    async findMicrofinanceLoan() {
        const { loan, offline } = await this.pos.bnMfFindLoan(this.state.record_number);
        if (!loan) {
            this.notification.add(
                offline
                    ? "Record not found on this POS (offline): it can be paid once the connection is back."
                    : "Record not found",
                { type: "warning" }
            );
        }
        return loan;
    },

    _mfInstallmentProduct() {
        const product = this.pos.bnMfProduct("microfinance_intallement_product");
        if (!product) {
            this.popup.add(ErrorPopup, {
                title: "Error",
                body: `${this.pos.company.microfinance_intallement_product} product not loaded in POS session.`,
            });
        }
        return product;
    },

    async _mfSetDonee(loan, selectedOrder) {
        if (loan.donee_id) {
            const partner = await this.getOrLoadPartner(loan.donee_id);
            if (partner) {
                this.assignPartnerToOrder(partner, selectedOrder);
            }
        }
    },

    /**
     * Installment: all unpaid installments are kept on the order; one line with
     * the amount due this month (else the oldest due), which the cashier can change.
     */
    async processMicrofinanceRecord(selectedOrder) {
        try {
            const loan = await this.findMicrofinanceLoan();
            if (!loan) return;
            if (loan.has_recovery) {
                this.notification.add(
                    "Recovery lines are created for this record. You cannot process installments.",
                    { type: 'danger' }
                );
                return;
            }
            if (loan.state !== 'done') {
                this.notification.add("Unauthorized Request State", { type: 'warning' });
                return;
            }
            const lines = loan.lines || [];
            if (!lines.length) {
                this.notification.add("No unpaid microfinance installments found", { type: 'warning' });
                return;
            }
            const product = this._mfInstallmentProduct();
            if (!product) return;

            const now = new Date();
            const dueThisMonth = lines.find((l) => {
                if (!l.due_date) return false;
                const [year, month] = l.due_date.split("-").map(Number);
                return month - 1 === now.getMonth() && year === now.getFullYear();
            });
            const suggestedAmount = (dueThisMonth || lines[0]).remaining_amount;

            // the cashier may change the amount: it settles the installments oldest first
            selectedOrder.add_product(product, programLine("microfinance", { quantity: 1, price_extra: suggestedAmount }, { edit: true }));
            this.notification.add(
                `Loaded ${lines.length} unpaid installment(s). Suggested amount: ${suggestedAmount}. You can modify the amount.`,
                { type: "info" }
            );
            await this._mfSetDonee(loan, selectedOrder);
            this.addExtraOrderData(selectedOrder, loan, lines.map((l) => ({ ...l })));
            this._closeConfirmed();
        } catch (error) {
            this.handleProcessingError(error);
        }
    },

    /** Recovery: the recovery installments due this month or overdue, each on its own line. */
    async processMicrofinanceRecoveryRecord(selectedOrder) {
        try {
            const loan = await this.findMicrofinanceLoan();
            if (!loan) return;
            // Recovery lines exist once the loan is sent to recovery.
            if (!['done', 'in_recovery'].includes(loan.state)) {
                this.notification.add("Unauthorized Request State", { type: 'warning' });
                return;
            }
            if (!loan.has_recovery) {
                this.notification.add("No microfinance recovery lines found for this record", { type: 'warning' });
                return;
            }
            const lines = loan.recovery_lines || [];
            if (!lines.length) {
                this.notification.add("No unpaid microfinance recovery installments found", { type: 'warning' });
                return;
            }
            // due this month or before (overdue): oldest first
            const now = new Date();
            const thisMonth = now.getFullYear() * 12 + now.getMonth();
            const monthOf = (l) => {
                const [year, month] = l.due_date.split("-").map(Number);
                return year * 12 + month - 1;
            };
            const due = lines
                .filter((l) => l.due_date && monthOf(l) <= thisMonth)
                .sort((a, b) => a.due_date.localeCompare(b.due_date) || a.id - b.id);
            if (!due.length) {
                this.notification.add("No microfinance recovery installments due this month or overdue", { type: 'warning' });
                return;
            }
            const overdue = due.filter((l) => monthOf(l) < thisMonth).length;
            const product = this._mfInstallmentProduct();
            if (!product) return;

            // what is still due on each; the cashier may change it: the amount paid
            // settles the recovery installments oldest first
            for (const line of due) {
                selectedOrder.add_product(product, programLine("microfinance",
                    { quantity: 1, price_extra: line.remaining_amount ?? line.amount }, { edit: true }));
            }
            this.notification.add(
                `Added ${due.length} recovery installment(s)` + (overdue ? `, ${overdue} of them overdue` : ""),
                { type: "success" });
            await this._mfSetDonee(loan, selectedOrder);
            this.addExtraOrderData(selectedOrder, loan, due.map((l) => ({ id: l.id, amount: l.remaining_amount ?? l.amount })));
            this._closeConfirmed();
        } catch (error) {
            this.handleProcessingError(error);
        }
    },

    addExtraOrderData(selectedOrder, record, lineIds=null) {
        super.addExtraOrderData(...arguments);
        if (this.action_type === 'mf') {
            selectedOrder.extra_data.microfinance = {
                record_number: record.name,
                microfinance_state: record.state,
                microfinance_id: record.id,
                microfinance_line_ids: lineIds,
                scan_timestamp: new Date().toISOString(),
                security_desposit: false
            };
        }
        if (this.action_type === 'mf recovery') {
            selectedOrder.extra_data.microfinance = {
                record_number: record.name,
                microfinance_state: record.state,
                microfinance_id: record.id,
                microfinance_recovery_line_ids: lineIds,
                scan_timestamp: new Date().toISOString(),
                security_desposit: false
            };
        }
    },
});

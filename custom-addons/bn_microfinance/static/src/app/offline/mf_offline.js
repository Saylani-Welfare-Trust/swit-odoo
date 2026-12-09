/** @odoo-module */

// Microfinance at the POS, offline too.
// The POS keeps the loans the cashier can see (what is still to pay on them)
// and finds a loan there when the server cannot be reached. Online, a loan is
// always read fresh from the server. The payment is applied to the loan by the
// server when it receives the order, so an order saved offline updates its
// loan once it is sent; until then the copy here is updated, so a second
// payment on the same loan sees what is left.

import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";

const STORE_KEY = "bn_mf_loans";
const REFRESH_MS = 5 * 60 * 1000; // every 5 minutes

const sameNumber = (loan, number) =>
    [loan.name, loan.old_system_record].some((n) => n && n.trim().toUpperCase() === number);

patch(PosStore.prototype, {
    async _processData() {
        await super._processData(...arguments);
        if (this._microFinanceCache !== false) {
            setTimeout(() => this.bnMfRefresh(), 3000);
            this._bnMfTimer = setInterval(() => this.bnMfRefresh(), REFRESH_MS);
        }
    },

    bnMfLoans() {
        return this.db.load(STORE_KEY, { loans: [], at: false });
    },

    _bnMfKeepPartners(partners) {
        const missing = (partners || []).filter((p) => !this.db.get_partner_by_id(p.id));
        if (missing.length) {
            this.db.add_partners(missing);
        }
    },

    /** All the loans of this cashier, kept on this POS. */
    async bnMfRefresh() {
        try {
            const data = await this.env.services.orm.silent.call(
                "microfinance", "bn_pos_mf_loans", [], { session_id: this.pos_session.id });
            this._bnMfKeepPartners(data.partners);
            this.db.save(STORE_KEY, { loans: data.loans, partners: data.partners, at: new Date().toISOString() });
        } catch (error) {
            if (!isConnectionLost(error)) {
                // no Microfinance access: nothing to keep
                this._microFinanceCache = false;
                clearInterval(this._bnMfTimer);
            }
        }
    },

    /**
     * The loan with this number: from the server, else (offline) from this POS.
     * Returns {loan, offline} or {loan: false, offline}.
     */
    async bnMfFindLoan(number) {
        number = (number || "").trim().toUpperCase();
        try {
            const data = await this.env.services.orm.silent.call(
                "microfinance", "bn_pos_mf_loan", [number], { session_id: this.pos_session.id });
            this._bnMfKeepPartners(data.partners);
            const loan = data.loans[0] || false;
            if (loan) {
                this._bnMfStore(loan);
            }
            return { loan, offline: false };
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const kept = this.bnMfLoans();
            this._bnMfKeepPartners(kept.partners);
            return { loan: kept.loans.find((l) => sameNumber(l, number)) || false, offline: true };
        }
    },

    _bnMfStore(loan) {
        const kept = this.bnMfLoans();
        kept.loans = kept.loans.filter((l) => l.id !== loan.id).concat([loan]);
        this.db.save(STORE_KEY, kept);
    },

    /** What this order paid, on the copy kept here (the server applies it to the loan). */
    bnMfPaidHere(mfData, amount) {
        const kept = this.bnMfLoans();
        const loan = kept.loans.find((l) => l.id === mfData.microfinance_id);
        if (!loan) {
            return;
        }
        if (mfData.security_desposit) {
            loan.deposit = { ...(loan.deposit || {}), state: "paid", amount };
        } else if ((mfData.microfinance_line_ids || []).length) {
            let left = amount;
            for (const line of loan.lines) {
                if (left <= 0) {
                    break;
                }
                const part = Math.min(line.remaining_amount, left);
                left -= part;
                line.paid_amount += part;
                line.remaining_amount -= part;
            }
            loan.lines = loan.lines.filter((l) => l.remaining_amount > 0);
        } else {
            const paid = new Set((mfData.microfinance_recovery_line_ids || []).map((l) => l.id));
            loan.recovery_lines = loan.recovery_lines.filter((l) => !paid.has(l.id));
        }
        this.db.save(STORE_KEY, kept);
    },

    /** The product named in a company setting, loaded with the POS (hidden from its list). */
    bnMfProduct(setting) {
        const name = this.company[setting];
        return Object.values(this.db.product_by_id || {}).find((p) => p.display_name === name || p.name === name);
    },
});

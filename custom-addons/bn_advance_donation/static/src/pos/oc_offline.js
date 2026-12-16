/** @odoo-module */

// Open contracts at the POS, offline too.
// The POS keeps the open contracts it can use (balance, credit) with their
// donors. Online, the contracts and the amount check always come fresh from
// the server. Offline, they come from the copy kept here, less what this POS
// used in orders the server has not received yet; the server settles the
// contract when it receives the order, and notes on the order and on the
// contract what went beyond what the contract allowed meanwhile.

import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { _t } from "@web/core/l10n/translation";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";
import { adPaymentMethods } from "./open_contract";

const STORE_KEY = "bn_oc_contracts";

patch(PosStore.prototype, {
    async _processData() {
        await super._processData(...arguments);
        if (adPaymentMethods(this).length) {
            setTimeout(() => this.bnOcRefresh(), 3000);
        } else {
            // no Advance Donation payment method here: open contracts are not used
            this.bnKeptStop("bnOcRefresh");
        }
    },

    bnOcKept() {
        return this.db.load(STORE_KEY, { contracts: [], used_here: [], at: false });
    },

    _bnOcKeepPartners(partners) {
        const missing = (partners || []).filter((p) => !this.db.get_partner_by_id(p.id));
        if (missing.length) {
            this.db.add_partners(missing);
        }
    },

    /** The open contracts this POS can use, kept here. */
    async bnOcRefresh() {
        // orders waiting for the server before the call: what they used is not in the answer
        const pending = this._bnOcPending();
        try {
            const data = await this.env.services.orm.silent.call(
                "advance.donation", "bn_pos_oc_contracts", [], { session_id: this.pos_session.id });
            if (data.no_access) {
                this.bnKeptStop("bnOcRefresh");
                return;
            }
            this._bnOcKeepPartners(data.partners);
            const kept = this.bnOcKept();
            this.db.save(STORE_KEY, {
                contracts: data.contracts,
                used_here: (kept.used_here || []).filter((u) => pending.has(u.uid)),
                at: new Date().toISOString(),
            });
        } catch (error) {
            if (!isConnectionLost(error)) {
                this.bnKeptStop("bnOcRefresh");
            }
        }
    },

    /** The ids of the orders still waiting for the server. */
    _bnOcPending() {
        return new Set(this.db.get_orders().map((o) => o.id));
    },

    /**
     * Fresh copies of ``contracts`` from the server. What orders already sent
     * used from them is in these copies: it is no longer counted here (only
     * orders that were still waiting when the server was asked stay counted).
     */
    _bnOcStore(contracts, donorId = false, pending = null) {
        const kept = this.bnOcKept();
        const ids = new Set(contracts.map((c) => c.id));
        kept.contracts = kept.contracts
            .filter((c) => !ids.has(c.id) && (!donorId || c.donor_id !== donorId))
            .concat(contracts);
        if (pending) {
            kept.used_here = (kept.used_here || []).filter((u) => !ids.has(u.contract_id) || pending.has(u.uid));
        }
        this.db.save(STORE_KEY, kept);
    },

    /**
     * The contract as this POS sees it: the kept copy less what orders not
     * sent yet used, plus the cash deposits not sent yet (negative amounts),
     * which pay the credit first, as on the server.
     */
    bnOcLocal(contract) {
        const moves = (this.bnOcKept().used_here || []).filter((u) => u.contract_id === contract.id);
        if (!moves.length) {
            return { ...contract };
        }
        let balance = contract.balance;
        let creditUsed = contract.credit_used || 0;
        for (const { amount } of moves) {
            if (amount > 0) {
                const fromBalance = Math.min(balance, amount);
                balance -= fromBalance;
                creditUsed += amount - fromBalance;
            } else {
                const deposit = -amount;
                const toCredit = Math.min(creditUsed, deposit);
                creditUsed -= toCredit;
                balance += deposit - toCredit;
            }
        }
        const creditLeft = contract.credit_active ? Math.max((contract.credit_limit || 0) - creditUsed, 0) : 0;
        return { ...contract, balance, credit_used: creditUsed, available: balance + creditLeft };
    },

    /**
     * The donor's open contracts: from the server, else (offline) from this
     * POS. To pay: those with something left; for a deposit: all of them.
     */
    async bnOcContracts(donorId, { deposit = false } = {}) {
        const pending = this._bnOcPending();
        try {
            const contracts = await this.env.services.orm.silent.call(
                "advance.donation", "get_pos_open_contracts", [donorId], { deposit });
            this._bnOcStore(contracts, donorId, pending);
            // still waiting for the server: what those orders used is not in its answer
            return { contracts: contracts.map((c) => this.bnOcLocal(c)), offline: false };
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const half = this.currency.rounding / 2;
            const contracts = this.bnOcKept().contracts
                .filter((c) => c.donor_id === donorId)
                .map((c) => this.bnOcLocal(c))
                .filter((c) => deposit || c.available > half);
            return { contracts, offline: true };
        }
    },

    /**
     * ok / warn / block for paying ``amount`` of the donor's order from the
     * contract: the server's answer, else (offline) the same rule on the copy kept here.
     */
    async bnOcCheck(contract, donorId, amount) {
        const pending = this._bnOcPending();
        try {
            const check = await this.env.services.orm.silent.call(
                "advance.donation", "check_pos_amount", [contract.id, donorId, amount]);
            if (check.contract) {
                this._bnOcStore([check.contract], false, pending);
            }
            return { ...check, offline: false };
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const kept = this.bnOcKept().contracts.find((c) => c.id === contract.id);
            if (!kept || kept.donor_id !== donorId) {
                return {
                    status: "block",
                    offline: true,
                    message: _t("%s is not kept on this POS for this donor: it can be used when the connection is back.",
                        contract.name),
                };
            }
            return { ...this.bnOcCheckLocal(this.bnOcLocal(kept), amount), offline: true };
        }
    },

    /** The server's rule (advance.donation._oc_check_amount) on a contract kept here. */
    bnOcCheckLocal(contract, amount) {
        const half = this.currency.rounding / 2;
        const fmt = (value) => this.env.utils.formatCurrency(value || 0);
        if (amount <= contract.balance + half) {
            return { status: "ok", message: "", contract };
        }
        if (amount <= contract.available + half) {
            return {
                status: "warn",
                contract,
                message: _t("%s has a balance of %s: %s will be on credit (credit limit %s, already used %s).",
                    contract.name, fmt(contract.balance), fmt(amount - contract.balance),
                    fmt(contract.credit_limit), fmt(contract.credit_used)),
            };
        }
        return {
            status: "block",
            contract,
            message: contract.credit_active
                ? _t("%s can use %s (balance %s plus the credit left).",
                    contract.name, fmt(contract.available), fmt(contract.balance))
                : _t("%s has a balance of %s and allows no credit.", contract.name, fmt(contract.balance)),
        };
    },

    /**
     * What a paid order used from its contract (or, negative, the cash it
     * deposited to it), kept until the server has the order.
     */
    bnOcUsedHere(order, contractId, amount) {
        if (!contractId || !amount) {
            return;
        }
        const kept = this.bnOcKept();
        kept.used_here = (kept.used_here || []).filter((u) => u.uid !== order.uid);
        kept.used_here.push({ uid: order.uid, contract_id: contractId, amount });
        this.db.save(STORE_KEY, kept);
    },
});

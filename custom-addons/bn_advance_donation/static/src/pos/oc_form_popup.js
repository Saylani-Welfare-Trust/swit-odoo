/** @odoo-module */

// POS Action Advance Donation: the Open Contract form, like the Donation In
// Kind form. The cashier picks the donor's contract and either
//  - "Give from the contract": the products given, with their quantities and
//    remarks. Saved, they become the order's lines (locked) and the payment
//    screen opens with the Advance Donation payment line for what the
//    contract covers; the rest, if any, is paid with another method.
//  - "Deposit to the contract": the amount the donor gives (cash or cheque).
//    Saved, the Advance Donation product for that amount is the order's line
//    and the payment screen opens.
// The server settles the contract when it receives the order (also offline).

import { AbstractAwaitablePopup } from "@point_of_sale/app/popup/abstract_awaitable_popup";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { ConfirmPopup } from "@point_of_sale/app/utils/confirm_popup/confirm_popup";
import { usePos } from "@point_of_sale/app/store/pos_hook";
import { useService } from "@web/core/utils/hooks";
import { onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { programLine } from "@bn_pos_custom_action/models/order";
import {
    DEPOSIT_KEY, OC_KEY, adPaymentMethods, formatAmount, orderContract, orderDeposit, setOrderContract,
    setOrderDeposit,
} from "./open_contract";

// The form's lines are program lines (tagged with OC_KEY / DEPOSIT_KEY):
// locked, and deleting one removes the form's whole use of the contract
// from the order. The keys are not registered as programs, so orders made
// before this form (untagged lines) can still be paid.

let nextLineKey = 1;

/** The products the form offers for a contract (see the server's _pos_contract_data). */
export function ocProducts(pos, contract) {
    const all = Object.values(pos.db.product_by_id || {});
    const allowed = new Set((contract && contract.product_ids) || []);
    if (allowed.size) {
        return all.filter((p) => allowed.has(p.id));
    }
    // no list on the contract's category: what this POS sells, but not the
    // donor's money (Advance Donation) nor the products of another POS Action
    return all.filter((p) => !p.is_advance_donation && !p.bn_pos_process && p.available_in_pos !== false);
}

export class OpenContractFormPopup extends AbstractAwaitablePopup {
    static template = "bn_advance_donation.OpenContractFormPopup";
    static defaultProps = { confirmText: _t("Save"), cancelText: _t("Discard") };

    setup() {
        super.setup();
        this.pos = usePos();
        this.popup = useService("popup");
        this.notification = useService("notification");
        // keystrokes go to the form, not to the order line underneath
        useService("number_buffer").use();
        const order = this.pos.get_order();
        this.donor = order.get_partner();
        const current = orderContract(order);
        const deposit = orderDeposit(order);
        this.state = useState({
            mode: deposit ? "deposit" : "pay",
            contracts: [],
            offline: false,
            loading: true,
            contractId: (deposit || current || {}).id || false,
            favor: (deposit || current || {}).register_name || "",
            amount: deposit ? this.depositAmount(order) : "",
            lines: this.linesFromOrder(order),
            saving: false,
        });
        onWillStart(() => this.loadContracts());
    }

    // ---- start ---------------------------------------------------------
    newLine(values = {}) {
        return { key: nextLineKey++, product_id: "", query: "", open: false, active: 0, quantity: 1, remarks: "",
                 ...values };
    }

    /** Opened again on the same order: its lines come back in the form. */
    linesFromOrder(order) {
        const lines = order.bnProgramLines(OC_KEY).map((line) => this.newLine({
            product_id: line.get_product().id,
            query: line.get_product().display_name,
            quantity: line.get_quantity(),
            remarks: line.get_customer_note() || "",
        }));
        return lines.length ? lines : [this.newLine()];
    }

    depositAmount(order) {
        return order.bnProgramLines(DEPOSIT_KEY).reduce((sum, l) => sum + l.get_price_with_tax(), 0) || "";
    }

    async loadContracts() {
        if (!this.donor) {
            this.state.loading = false;
            return;
        }
        try {
            // deposit: every open contract of the donor; to give: those with something left
            const { contracts, offline } = await this.pos.bnOcContracts(this.donor.id, { deposit: true });
            this.state.contracts = contracts;
            this.state.offline = offline;
            if (!contracts.some((c) => c.id === this.state.contractId)) {
                const usable = this.usableContracts;
                this.state.contractId = (usable[0] || contracts[0] || {}).id || false;
            }
            await this.loadContractProducts();
        } catch (e) {
            this.showError(e?.data?.message || e?.message || _t("The open contracts could not be read."));
        } finally {
            this.state.loading = false;
        }
    }

    /** A contract's category lists products this POS has not loaded: fetch them. */
    async loadContractProducts() {
        const missing = [...new Set(this.state.contracts.flatMap((c) => c.product_ids || []))]
            .filter((id) => !this.pos.db.get_product_by_id(id));
        if (missing.length && !this.state.offline) {
            try {
                await this.pos._addProducts(missing, false);
            } catch {
                // the products stay unavailable here; the form says so
            }
        }
    }

    // ---- contract ------------------------------------------------------
    get half() {
        return this.pos.currency.rounding / 2;
    }

    get usableContracts() {
        return this.state.contracts.filter((c) => (c.available || 0) > this.half);
    }

    get shownContracts() {
        return this.state.mode === "pay" ? this.usableContracts : this.state.contracts;
    }

    get contract() {
        return this.state.contracts.find((c) => c.id === Number(this.state.contractId)) || null;
    }

    fmt(amount) {
        return formatAmount(this.env, amount);
    }

    contractLabel(c) {
        let label = `${c.name}${c.category ? " (" + c.category + ")" : ""} - ${_t("Balance")} ${this.fmt(c.balance)}`;
        if (c.credit_active) {
            label += ` - ${_t("Available")} ${this.fmt(c.available)}`;
        }
        if (c.credit_used) {
            label += ` - ${_t("Credit used")} ${this.fmt(c.credit_used)}`;
        }
        return label;
    }

    setMode(mode) {
        this.state.mode = mode;
        if (!this.shownContracts.some((c) => c.id === Number(this.state.contractId))) {
            this.state.contractId = (this.shownContracts[0] || {}).id || false;
        }
    }

    onContractChange(ev) {
        this.state.contractId = Number(ev.target.value) || false;
        // a product the new contract does not allow is taken off its line
        const allowed = new Set(this.products.map((p) => p.id));
        for (const line of this.state.lines) {
            if (line.product_id && !allowed.has(Number(line.product_id))) {
                line.product_id = "";
                line.query = "";
            }
        }
    }

    // ---- products ------------------------------------------------------
    get products() {
        return ocProducts(this.pos, this.contract)
            .map((p) => ({ id: p.id, name: p.display_name, uom: this.unitName(p.uom_id), product: p }))
            .sort((a, b) => a.name.localeCompare(b.name));
    }

    unitName(uom) {
        if (!uom) {
            return "";
        }
        const id = Array.isArray(uom) ? uom[0] : uom;
        return this.pos.units_by_id?.[id]?.name || (Array.isArray(uom) ? uom[1] : "") || "";
    }

    productOf(line) {
        const product = this.pos.db.get_product_by_id(Number(line.product_id));
        return product ? { id: product.id, name: product.display_name, uom: this.unitName(product.uom_id), product }
            : null;
    }

    unitPrice(line) {
        const found = this.productOf(line);
        if (!found) {
            return 0;
        }
        const order = this.pos.get_order();
        return found.product.get_price(order.pricelist, parseFloat(line.quantity) || 1);
    }

    lineTotal(line) {
        return this.unitPrice(line) * (parseFloat(line.quantity) || 0);
    }

    get total() {
        return this.filledLines.reduce((sum, l) => sum + this.lineTotal(l), 0);
    }

    /** What the contract covers of the total, and what is left to pay with another method. */
    get covered() {
        return Math.min(this.total, Math.max(this.contract?.available || 0, 0));
    }

    get toPay() {
        return Math.max(this.total - this.covered, 0);
    }

    get onCredit() {
        return Math.max(this.covered - Math.max(this.contract?.balance || 0, 0), 0);
    }

    matches(line) {
        const words = (line.query || "").toLowerCase().split(/\s+/).filter(Boolean);
        const taken = new Set(this.state.lines.filter((l) => l !== line && l.product_id).map((l) => Number(l.product_id)));
        return this.products
            .filter((p) => !taken.has(p.id))
            .filter((p) => words.every((w) => p.name.toLowerCase().includes(w)))
            .slice(0, 50);
    }

    onSearchInput(line, ev) {
        line.query = ev.target.value;
        line.product_id = "";
        line.open = true;
        line.active = 0;
    }

    onSearchFocus(line) {
        line.open = true;
        line.active = 0;
    }

    onSearchBlur(line) {
        // let a click on a result land first
        setTimeout(() => {
            line.open = false;
            const product = this.productOf(line);
            line.query = product ? product.name : "";
        }, 200);
    }

    onSearchKeydown(line, ev) {
        const results = this.matches(line);
        if (ev.key === "ArrowDown") {
            line.open = true;
            line.active = Math.min(line.active + 1, results.length - 1);
            ev.preventDefault();
        } else if (ev.key === "ArrowUp") {
            line.active = Math.max(line.active - 1, 0);
            ev.preventDefault();
        } else if (ev.key === "Enter") {
            if (line.open && results[line.active]) {
                this.selectProduct(line, results[line.active]);
            }
            ev.preventDefault();
        } else if (ev.key === "Escape") {
            line.open = false;
            ev.stopPropagation();
        }
    }

    selectProduct(line, product) {
        line.product_id = product.id;
        line.query = product.name;
        line.open = false;
    }

    addLine() {
        this.state.lines.push(this.newLine());
    }

    removeLine(line) {
        this.state.lines = this.state.lines.filter((l) => l.key !== line.key);
        if (!this.state.lines.length) {
            this.addLine();
        }
    }

    get filledLines() {
        return this.state.lines.filter((l) => l.product_id);
    }

    // ---- save ----------------------------------------------------------
    showError(body) {
        this.popup.add(ErrorPopup, { title: _t("Open Contract"), body });
    }

    /** Lines on the order that are not this form's: the form starts from an empty order. */
    otherLines(order) {
        return order.get_orderlines().filter((l) => ![OC_KEY, DEPOSIT_KEY].includes(l.bn_program));
    }

    validate() {
        const order = this.pos.get_order();
        if (!this.donor) {
            return _t("Select the donor first (Customer button).");
        }
        if (!this.contract) {
            return this.state.contracts.length
                ? _t("Choose the open contract.")
                : (this.state.offline
                    ? _t("You are offline and no open contract of %s is kept on this POS.", this.donor.name)
                    : _t("%s has no approved open contract: it is created and approved in Advance Donation first.",
                        this.donor.name));
        }
        if (this.otherLines(order).length) {
            return _t("This order already has other products. Pay or delete them first: the Open Contract form starts from an empty order.");
        }
        if (this.state.mode === "deposit") {
            if (!((parseFloat(this.state.amount) || 0) > this.half)) {
                return _t("Enter the amount the donor gives.");
            }
            if (!this.depositProduct) {
                return _t("No Advance Donation product is available at this POS.");
            }
            return false;
        }
        if (!adPaymentMethods(this.pos).length) {
            return _t("Open contracts are not ready here: set the Advance Donation Liability Account (Advance Donation > Settings), then close and reopen this session.");
        }
        if (!((this.contract.available || 0) > this.half)) {
            return _t("%s has nothing left to use.", this.contract.name);
        }
        const lines = this.filledLines;
        if (!lines.length) {
            return _t("Add at least one product.");
        }
        const seen = new Set();
        for (const line of lines) {
            const product = this.productOf(line);
            if (!((parseFloat(line.quantity) || 0) > 0)) {
                return _t("The quantity of %s must be more than zero.", product?.name || "");
            }
            if (seen.has(Number(line.product_id))) {
                return _t("%s is on two lines: put its whole quantity on one line.", product?.name || "");
            }
            seen.add(Number(line.product_id));
        }
        return false;
    }

    get depositProduct() {
        return Object.values(this.pos.db.product_by_id || {}).find((p) => p.is_advance_donation) || null;
    }

    /** The form's lines replace those it put on the order before. */
    clearFormLines(order) {
        for (const line of order.get_orderlines().filter((l) => [OC_KEY, DEPOSIT_KEY].includes(l.bn_program))) {
            order.removeOrderline(line);
        }
        setOrderContract(order, null);
        setOrderDeposit(order, null);
    }

    async confirm() {
        if (this.state.saving) {
            return;
        }
        const error = this.validate();
        if (error) {
            return this.showError(error);
        }
        this.state.saving = true;
        try {
            const ok = this.state.mode === "deposit" ? await this.saveDeposit() : await this.saveGive();
            if (ok) {
                super.confirm();
                this.pos.showScreen("PaymentScreen");
            }
        } catch (e) {
            this.showError(e?.data?.message || e?.message || _t("The open contract could not be used."));
        } finally {
            this.state.saving = false;
        }
    }

    async saveGive() {
        const order = this.pos.get_order();
        const contract = this.contract;
        // what the order will cost, before anything is changed on it
        let check = await this.pos.bnOcCheck(contract, this.donor.id, this.total);
        if (check.status === "block") {
            const { confirmed } = await this.popup.add(ConfirmPopup, {
                title: _t("Not enough on %s", contract.name),
                body: check.message + "\n" + _t("Use it for %s and take the rest (%s) with another payment method?",
                    this.fmt(check.contract?.available ?? contract.available),
                    this.fmt(this.total - (check.contract?.available ?? contract.available))),
            });
            if (!confirmed) {
                return false;
            }
        } else if (check.status === "warn") {
            const { confirmed } = await this.popup.add(ConfirmPopup, { title: _t("Credit"), body: check.message });
            if (!confirmed) {
                return false;
            }
        }
        this.clearFormLines(order);
        for (const line of this.filledLines) {
            const product = this.pos.db.get_product_by_id(Number(line.product_id));
            const added = await order.add_product(product, programLine(OC_KEY, { quantity: parseFloat(line.quantity) }));
            if (added && (line.remarks || "").trim()) {
                added.set_customer_note(line.remarks.trim());
            }
        }
        // the contract as checked now (offline: the copy kept here, less what it used meanwhile)
        setOrderContract(order, {
            ...contract, ...(check.contract || {}), register_name: (this.state.favor || "").trim() || false,
        });
        this.notification.add(check.offline || this.state.offline
            ? _t("You are offline: %s will pay this order. The contract is settled when the order is sent.", contract.name)
            : _t("%s will pay this order.", contract.name),
        { type: check.offline || this.state.offline ? "warning" : "info" });
        return true;
    }

    async saveDeposit() {
        const order = this.pos.get_order();
        const amount = parseFloat(this.state.amount);
        this.clearFormLines(order);
        await order.add_product(this.depositProduct, programLine(DEPOSIT_KEY, {
            quantity: 1, price: amount, extras: { price_type: "manual" },
        }));
        setOrderDeposit(order, { ...this.contract, register_name: (this.state.favor || "").trim() || false });
        this.notification.add(
            _t("%s will be deposited to %s: cash when the order is sent, a cheque when it is cleared.",
                this.fmt(amount), this.contract.name),
            { type: this.state.offline ? "warning" : "info" });
        return true;
    }

    getPayload() {
        return true;
    }
}

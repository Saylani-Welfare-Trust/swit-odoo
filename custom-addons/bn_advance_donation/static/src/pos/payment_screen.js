/** @odoo-module */

import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { ConfirmPopup } from "@point_of_sale/app/utils/confirm_popup/confirm_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { adPaymentMethods, orderContract, orderDeposit, paidInCash } from "./open_contract";

patch(PaymentScreen.prototype, {
    /** The order paid from an open contract gets its Advance Donation payment line. */
    onMounted() {
        super.onMounted(...arguments);
        const order = this.currentOrder;
        const contract = orderContract(order);
        const [method] = adPaymentMethods(this.pos);
        if (!contract || !method || order.get_paymentlines().some((l) => l.payment_method.is_advance_donation)) {
            return;
        }
        const amount = Math.min(order.get_due(), contract.available || 0);
        if (amount > 0 && this.addNewPaymentLine(method)) {
            order.selected_paymentline.set_amount(amount);
        }
    },

    async _isOrderValid(isForceValidate) {
        const order = this.currentOrder;
        const deposit = orderDeposit(order);
        if (deposit) {
            const partner = order.get_partner();
            if (!partner || partner.id !== deposit.donor_id) {
                this.popup.add(ErrorPopup, {
                    title: _t("Advance Donation"),
                    body: _t("%s belongs to another donor: choose the contract again (Actions > Advance Donation).",
                        deposit.name),
                });
                return false;
            }
        }
        const adLines = order.get_paymentlines().filter((l) => l.payment_method.is_advance_donation);
        if (adLines.length) {
            const error = (body) => {
                this.popup.add(ErrorPopup, { title: _t("Advance Donation"), body });
                return false;
            };
            const contract = orderContract(order);
            if (!contract) {
                return error(_t("Choose the open contract first: Actions > Advance Donation."));
            }
            const partner = order.get_partner();
            if (!partner || partner.id !== contract.donor_id) {
                return error(_t("%s belongs to another donor: choose the contract again.", contract.name));
            }
            const amount = adLines.reduce((sum, l) => sum + l.get_amount(), 0);
            let check;
            try {
                // offline: checked on the copy kept on this POS (see oc_offline.js)
                check = await this.pos.bnOcCheck(contract, partner.id, amount);
            } catch (e) {
                return error(e?.data?.message || e?.message || _t("The open contract could not be checked."));
            }
            if (check.status === "block") {
                return error(check.message);
            }
            if (check.status === "warn" && !isForceValidate) {
                const { confirmed } = await this.popup.add(ConfirmPopup, { title: _t("Credit"), body: check.message });
                if (!confirmed) {
                    return false;
                }
            }
        }
        return super._isOrderValid(...arguments);
    },

    /** What the order used from its contract stays counted on this POS until the server has it. */
    async validateOrder(isForceValidate) {
        const order = this.currentOrder;
        const contract = orderContract(order);
        const result = await super.validateOrder(...arguments);
        if (contract && order.finalized) {
            const amount = order.get_paymentlines()
                .filter((l) => l.payment_method.is_advance_donation)
                .reduce((sum, l) => sum + l.get_amount(), 0);
            this.pos.bnOcUsedHere(order, contract.id, amount);
        }
        const deposit = orderDeposit(order);
        if (deposit && order.finalized && paidInCash(order)) {
            // cash: on the contract as soon as the server has the order (a cheque only once it is cleared)
            const amount = order.get_orderlines()
                .filter((l) => l.get_product().is_advance_donation)
                .reduce((sum, l) => sum + Math.max(l.get_price_with_tax(), 0), 0);
            this.pos.bnOcUsedHere(order, deposit.id, -amount);
        }
        return result;
    },
});

patch(PaymentScreen.prototype, {
    /** The Advance Donation method is no button: its line comes from the open contract. */
    setup() {
        super.setup(...arguments);
        this.payment_methods_from_config = this.payment_methods_from_config.filter(
            (method) => !method.is_advance_donation);
    },
});

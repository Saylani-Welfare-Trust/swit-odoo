/** @odoo-module */

import { ActionScreen } from "@bn_pos_custom_action/app/action_screen/action_screen";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { ConfirmPopup } from "@point_of_sale/app/utils/confirm_popup/confirm_popup";
import { SelectionPopup } from "@point_of_sale/app/utils/input_popups/selection_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { adPaymentMethods, formatAmount, orderContract, setOrderContract } from "./open_contract";

patch(ActionScreen.prototype, {
    get checkAdvanceDonationAccess() {
        return this.pos._advanceDonation || false;
    },

    /**
     * Advance Donation: pay this order from one of the donor's open
     * contracts (approved, not closed, with something left to use).
     */
    async clickAdvanceDonation() {
        const order = this.pos.get_order();
        const donor = order.get_partner();
        const error = (body) => this.popup.add(ErrorPopup, { title: _t("Advance Donation"), body });
        if (!donor) {
            return error(_t("Select the donor (customer) first."));
        }
        if (!order.get_orderlines().length) {
            return error(_t("Add the products to give first."));
        }
        if (!adPaymentMethods(this.pos).length) {
            return error(_t("Open contracts are not ready here: set the Advance Donation Liability Account (Advance Donation > Settings), then close and reopen this session."));
        }
        let contracts, offline;
        try {
            ({ contracts, offline } = await this.pos.bnOcContracts(donor.id));
        } catch (e) {
            return error(e?.data?.message || e?.message || _t("The open contracts could not be read."));
        }
        if (!contracts.length) {
            return error(offline
                ? _t("You are offline and no open contract of %s with an amount left is kept on this POS.", donor.name)
                : _t("%s has no approved open contract with an amount left to use.", donor.name));
        }
        const current = orderContract(order);
        const { confirmed, payload: contract } = await this.popup.add(SelectionPopup, {
            title: _t("Open Contracts of %s", donor.name),
            list: contracts.map((c) => ({
                id: c.id,
                item: c,
                isSelected: Boolean(current && current.id === c.id),
                label: `${c.name}${c.category ? " (" + c.category + ")" : ""} - `
                    + _t("Balance %s, Available %s", formatAmount(this.env, c.balance), formatAmount(this.env, c.available)),
            })),
        });
        if (!confirmed) {
            return;
        }
        const total = order.get_total_with_tax();
        let check;
        try {
            check = await this.pos.bnOcCheck(contract, donor.id, total);
        } catch (e) {
            return error(e?.data?.message || e?.message || _t("The open contract could not be checked."));
        }
        if (check.status === "block") {
            const ok = await this.popup.add(ConfirmPopup, {
                title: _t("Not enough on %s", contract.name),
                body: check.message + "\n" + _t(
                    "Use it for %s and take the rest with another payment method?",
                    formatAmount(this.env, contract.available)),
            });
            if (!ok.confirmed) {
                return;
            }
        } else if (check.status === "warn") {
            const ok = await this.popup.add(ConfirmPopup, { title: _t("Credit"), body: check.message });
            if (!ok.confirmed) {
                return;
            }
        }
        // the contract as checked now (offline: the copy kept on this POS, less what it used meanwhile)
        setOrderContract(order, check.contract ? { ...contract, ...check.contract } : contract);
        this.notification.add(offline || check.offline
            ? _t("You are offline: %s will pay this order. The contract is settled when the order is sent.", contract.name)
            : _t("%s will pay this order.", contract.name), { type: offline || check.offline ? "warning" : "info" });
        this.cancel();
    },
});

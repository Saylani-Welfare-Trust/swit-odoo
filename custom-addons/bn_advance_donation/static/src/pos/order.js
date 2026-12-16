/** @odoo-module */

import { Order } from "@point_of_sale/app/store/models";
import { patch } from "@web/core/utils/patch";
import { orderContract, orderDeposit } from "./open_contract";

patch(Order.prototype, {
    export_for_printing() {
        const result = super.export_for_printing(...arguments);
        const contract = orderContract(this);
        const amount = this.get_paymentlines()
            .filter((line) => line.payment_method && line.payment_method.is_advance_donation)
            .reduce((sum, line) => sum + line.get_amount(), 0);
        // the receipt says which open contract paid the order, how much, and
        // what it had left then (as checked when the order was paid)
        if (contract && amount) {
            const balance = Math.max(contract.balance || 0, 0);
            result.advance_donation_oc = {
                name: contract.name,
                amount,
                register_name: contract.register_name || false,
                balance_left: Math.max(balance - amount, 0),
                credit_used: (contract.credit_used || 0) + Math.max(amount - balance, 0),
            };
        } else {
            result.advance_donation_oc = false;
        }
        // the receipt says which open contract the donor's money goes to
        const deposit = orderDeposit(this);
        result.advance_donation_oc_deposit = deposit
            ? { name: deposit.name, register_name: deposit.register_name || false }
            : false;
        return result;
    },
});

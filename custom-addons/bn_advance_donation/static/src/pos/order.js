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
        // the receipt says which open contract paid the order, and how much
        result.advance_donation_oc = contract && amount ? { name: contract.name, amount } : false;
        // the receipt says which open contract the donor's money goes to
        const deposit = orderDeposit(this);
        result.advance_donation_oc_deposit = deposit ? { name: deposit.name } : false;
        return result;
    },
});

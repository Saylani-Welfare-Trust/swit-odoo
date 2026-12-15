/** @odoo-module */

// The order settled against an open contract (Advance Donation): the
// contract is kept in order.extra_data[OC_KEY]; the amount is paid with the
// Advance Donation payment method; the server makes the contract's lines.
export const OC_KEY = "advance_donation_oc";

export function orderContract(order) {
    return (order && order.extra_data && order.extra_data[OC_KEY]) || null;
}

// The order whose money (Advance Donation products, paid in cash or by
// cheque) is deposited to an open contract: the server adds its receipts to
// the contract (cash: when it gets the order, cheque: when it is cleared).
export const DEPOSIT_KEY = "advance_donation_oc_deposit";

export function orderDeposit(order) {
    return (order && order.extra_data && order.extra_data[DEPOSIT_KEY]) || null;
}

export function setOrderDeposit(order, contract) {
    if (!order.extra_data) {
        order.extra_data = {};
    }
    if (contract) {
        delete order.extra_data[OC_KEY];
        order.extra_data[DEPOSIT_KEY] = { id: contract.id, name: contract.name, donor_id: contract.donor_id };
    } else {
        delete order.extra_data[DEPOSIT_KEY];
    }
}

/** An order of Advance Donation products only: the money the donor gives. */
export function isDepositOrder(order) {
    const lines = order.get_orderlines();
    return lines.length > 0 && lines.every((line) => line.get_product().is_advance_donation);
}

/** As the server decides (pos.order._is_paid_in_cash): the first payment is cash. */
export function paidInCash(order) {
    const [first] = order.get_paymentlines();
    const method = first && first.payment_method;
    return Boolean(method && (method.is_cash_count || (method.name || "").toLowerCase().includes("cash")));
}

export function setOrderContract(order, contract) {
    if (!order.extra_data) {
        order.extra_data = {};
    }
    if (contract) {
        delete order.extra_data[DEPOSIT_KEY];
        order.extra_data[OC_KEY] = {
            id: contract.id,
            name: contract.name,
            donor_id: contract.donor_id,
            balance: contract.balance,
            available: contract.available,
        };
    } else {
        delete order.extra_data[OC_KEY];
    }
}

export function adPaymentMethods(pos) {
    return pos.payment_methods.filter(
        (method) => method.is_advance_donation && pos.config.payment_method_ids.includes(method.id));
}

export function formatAmount(env, amount) {
    return env.utils.formatCurrency(amount || 0);
}

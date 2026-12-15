/** @odoo-module */

// The order settled against an open contract (Advance Donation): the
// contract is kept in order.extra_data[OC_KEY]; the amount is paid with the
// Advance Donation payment method; the server makes the contract's lines.
export const OC_KEY = "advance_donation_oc";

export function orderContract(order) {
    return (order && order.extra_data && order.extra_data[OC_KEY]) || null;
}

export function setOrderContract(order, contract) {
    if (!order.extra_data) {
        order.extra_data = {};
    }
    if (contract) {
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

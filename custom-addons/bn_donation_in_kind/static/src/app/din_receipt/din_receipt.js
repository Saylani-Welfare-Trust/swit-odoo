/** @odoo-module */

// Receipt of a Donation In Kind saved while the POS is offline.
// Printed by the POS itself (no server needed), like the order receipt;
// the DIK number is given when the form reaches the server, so the
// receipt carries the form's own reference, kept on the record.

import { Component } from "@odoo/owl";

export class DonationInKindReceipt extends Component {
    static template = "bn_donation_in_kind.DonationInKindReceipt";
    static props = { data: Object };
}

function two(n) {
    return (n < 10 ? "0" : "") + n;
}

/** What the receipt shows, from the form as it was saved. */
export function dinReceiptData(pos, donor, payload, products) {
    const date = new Date();
    const cashier = pos.get_cashier();
    const names = Object.fromEntries(products.map((p) => [p.id, p]));
    return {
        company: pos.company.name,
        branch: pos.config.branch_name || cashier?.branch_name || "",
        ref: payload.offline_ref,
        donor: payload.favor || donor.name || "-",
        cnic: donor.cnic_no || donor.bn_offline_vals?.cnic_no || "-",
        mobile: donor.mobile || donor.phone || donor.bn_offline_vals?.mobile || "-",
        date: `${two(date.getDate())}-${two(date.getMonth() + 1)}-${date.getFullYear()} ${two(date.getHours())}:${two(date.getMinutes())}`,
        cashier: cashier?.name || "",
        lines: payload.lines.map((l) => ({
            name: names[l.product_id]?.name || "",
            uom: names[l.product_id]?.uom || "",
            qty: l.quantity,
            remarks: l.remarks,
        })),
    };
}

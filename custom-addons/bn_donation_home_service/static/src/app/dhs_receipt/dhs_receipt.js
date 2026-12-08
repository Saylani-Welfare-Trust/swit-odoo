/** @odoo-module */

// Provisional receipt of a Donation Home Service created while the POS is
// offline. Printed by the POS itself (no server needed), laid out like the
// server's receipt; the DHS number is given when the order reaches the
// server, so the receipt carries the order's own reference, kept on the record.

import { Component } from "@odoo/owl";

export class DonationHomeServiceReceipt extends Component {
    static template = "bn_donation_home_service.DonationHomeServiceReceipt";
    static props = { data: Object };
}

function two(n) {
    return (n < 10 ? "0" : "") + n;
}

function money(value) {
    return Math.round(value || 0).toLocaleString("en-US");
}

/** What the receipt shows, from the order as it was saved. */
export function dhsReceiptData(pos, donor, payload) {
    const date = new Date();
    const cashier = pos.get_cashier();
    const lines = payload.order_lines.map((l) => {
        const product = pos.db.get_product_by_id(l.product_id);
        return {
            name: product ? product.display_name : "",
            qty: l.quantity,
            rate: money(l.price),
            amount: money(l.price * l.quantity),
            remarks: (l.remarks || "").trim(),
        };
    });
    const total = payload.order_lines.reduce((sum, l) => sum + l.price * l.quantity, 0) + (payload.service_charges || 0);
    return {
        company: pos.company.name,
        branch: pos.config.branch_name || cashier?.branch_name || "",
        ref: payload.offline_ref,
        donor: payload.favor || donor.name || "-",
        cnic: donor.cnic_no || donor.bn_offline_vals?.cnic_no || "-",
        mobile: donor.mobile || donor.phone || donor.bn_offline_vals?.mobile || "-",
        address: payload.address || "-",
        date: `${two(date.getDate())}-${two(date.getMonth() + 1)}-${date.getFullYear()} ${two(date.getHours())}:${two(date.getMinutes())}`,
        cashier: cashier?.name || "",
        service_charges: money(payload.service_charges),
        total: money(total),
        lines,
    };
}

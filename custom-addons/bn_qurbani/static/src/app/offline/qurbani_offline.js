/** @odoo-module */

// Qurbani at the POS, offline too.
// The POS keeps the slots offered for each of its Qurbani products and the
// Qurbani days. Loaded 3 s after the POS opens, then every 5 minutes and
// each time the slot picker opens online.
// Offline, the slot picker and the day check use that copy. At Validate no
// booking is made: the order carries the booking request with its own
// reference, and the server books it when the paid order arrives (once; the
// next free slot if this one filled up meanwhile; else the order is marked
// "Qurbani to Book"). The hissa sold here and not yet sent are taken off the
// kept slots, so this POS cannot oversell its own copy.

import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";

const STORE_KEY = "bn_qurbani_slots";
const REFRESH_MS = 5 * 60 * 1000; // every 5 minutes

export function isQurbaniProduct(product) {
    return Boolean(
        product &&
            product.is_livestock &&
            product.detailed_type === "product" &&
            (product.categ?.name || "").toLowerCase().includes("qurbani")
    );
}

export function newQurbaniRef(sessionId) {
    const d = new Date();
    const two = (n) => String(n).padStart(2, "0");
    const stamp = `${two(d.getFullYear() % 100)}${two(d.getMonth() + 1)}${two(d.getDate())}-${two(d.getHours())}${two(d.getMinutes())}${two(d.getSeconds())}`;
    const random = Math.random().toString(36).slice(2, 6).toUpperCase().padEnd(4, "0");
    return `QRB-${sessionId || 0}-${stamp}-${random}`;
}

/** The slots with the hissa sold here and not yet sent taken off; full slots left out. */
export function slotsLessPending(data, pending) {
    const result = {};
    for (const [city, locations] of Object.entries(data || {})) {
        for (const [location, slots] of Object.entries(locations || {})) {
            const left = (slots || [])
                .map((slot) => ({ ...slot, remaining_hissa: (slot.remaining_hissa || 0) - (pending[slot.slot_demand_id] || 0) }))
                .filter((slot) => slot.remaining_hissa > 0);
            if (left.length) {
                result[city] = result[city] || {};
                result[city][location] = left;
            }
        }
    }
    return result;
}

/** As qurbani.day.validate_qurbani_day, on the kept days. */
export function checkKeptDay(days, dayId, today) {
    const day = (days || []).find((d) => d.id === dayId);
    if (!day) {
        return { valid: false, message: "Selected Qurbani day not found." };
    }
    if (day.date && day.date < today) {
        return { valid: false, message: "Selected Qurbani day has already passed." };
    }
    return { valid: true };
}

patch(PosStore.prototype, {
    async _processData() {
        await super._processData(...arguments);
        setTimeout(() => this.bnQurbaniRefresh(), 3000);
        this._bnQurbaniTimer = setInterval(() => this.bnQurbaniRefresh(), REFRESH_MS);
    },

    bnQurbaniKept() {
        return this.db.load(STORE_KEY, { slots: {}, days: [], at: false });
    },

    _bnQurbaniProductIds() {
        return Object.values(this.db.product_by_id || {}).filter(isQurbaniProduct).map((p) => p.id);
    },

    /** Hissa per slot demand sold on this POS and not yet received by the server. */
    bnQurbaniPending() {
        const pending = {};
        for (const order of this.db.get_orders() || []) {
            const booking = order.data?.extra_data?.qurbani_booking;
            for (const line of booking?.order_lines || []) {
                const demandId = line.qurbani_schedule?.slot?.slot_demand_id;
                if (demandId) {
                    pending[demandId] = (pending[demandId] || 0) + (parseInt(line.quantity) || 0);
                }
            }
        }
        return pending;
    },

    /** The slots of this POS's Qurbani products and the days, kept. False offline. */
    async bnQurbaniRefresh() {
        const productIds = this._bnQurbaniProductIds();
        if (!productIds.length || this._bnQurbaniNoAccess) {
            return false;
        }
        try {
            const data = await this.env.services.orm.silent.call(
                "distribution.schedule", "bn_pos_qurbani_offline", [productIds]);
            const kept = { ...data, at: new Date().toISOString() };
            this.db.save(STORE_KEY, kept);
            return kept;
        } catch (error) {
            if (!isConnectionLost(error)) {
                this._bnQurbaniNoAccess = true;
                clearInterval(this._bnQurbaniTimer);
            }
            return false;
        }
    },

    /** {data, offline}: the slots offered for this product, less what this POS sold not yet sent. */
    async bnQurbaniSlots(productId) {
        let data;
        let offline = false;
        try {
            data = await this.env.services.orm.silent.call("distribution.schedule", "get_distribution_details", [productId]);
            const kept = this.bnQurbaniKept();
            kept.slots = { ...(kept.slots || {}), [String(productId)]: data };
            this.db.save(STORE_KEY, kept);
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            data = this.bnQurbaniKept().slots?.[String(productId)] || {};
            offline = true;
        }
        return { data: slotsLessPending(data, this.bnQurbaniPending()), offline };
    },

    async bnQurbaniCheckDay(dayId) {
        try {
            return await this.env.services.orm.silent.call("qurbani.day", "validate_qurbani_day", [dayId]);
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const d = new Date();
            const today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
            return checkKeptDay(this.bnQurbaniKept().days, dayId, today);
        }
    },
});

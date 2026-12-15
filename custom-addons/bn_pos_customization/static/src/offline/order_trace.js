/** @odoo-module */
// Order tracking (bn.pos.order.trace): the server records every order that
// reaches it; this tells it about the ones that did not. When an order cannot
// be saved (the server could not be reached, so the receipt is printed without
// its DN number, or the server refused it), the device notes it in its own
// queue and sends that note with a copy of the order as soon as it can. Every
// minute it also reports the orders still waiting on this device. So an order
// whose receipt was printed is never only on one browser: a manager sees it
// in Point of Sale > Orders > Order Tracking and can send it again from there.
import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { ConnectionLostError } from "@web/core/network/rpc_service";

const REPORT_MS = 60000;
const MAX_KEPT = 500;

patch(PosStore.prototype, {
    async setup() {
        await super.setup(...arguments);
        this._bnTraceTimer = setInterval(() => this.bnSendOrderTrace(), REPORT_MS);
    },

    bnTraceKey() {
        return `bn_pos_order_trace_${this.config?.id || 0}`;
    },

    bnTraceQueue() {
        try {
            return JSON.parse(localStorage.getItem(this.bnTraceKey()) || "[]");
        } catch {
            return [];
        }
    },

    bnTraceKeep(queue) {
        try {
            localStorage.setItem(this.bnTraceKey(), JSON.stringify(queue.slice(-MAX_KEPT)));
        } catch (error) {
            console.warn("POS order tracking: could not keep the note", error);
        }
    },

    /** Note what happened to these orders (as sent to the server). */
    bnTraceNote(stage, orders, message) {
        const uids = new Set(orders.map((order) => order.id));
        // one note per order and stage: the latest
        const queue = this.bnTraceQueue().filter((e) => !(e.stage === stage && uids.has(e.order?.id)));
        const at = new Date().toISOString();
        for (const order of orders) {
            queue.push({ stage, message: message || false, at, order });
        }
        this.bnTraceKeep(queue);
    },

    /** Send the notes, and the orders still waiting on this device. */
    async bnSendOrderTrace() {
        if (this._bnTraceSending) {
            return;
        }
        const notes = this.bnTraceQueue();
        const waiting = this.db.get_orders().map((order) => ({ stage: "waiting", order }));
        if (!notes.length && !waiting.length) {
            return;
        }
        this._bnTraceSending = true;
        try {
            await this.orm.silent.call("bn.pos.order.trace", "log_client_events", [[...notes, ...waiting]]);
            const sent = new Set(notes.map((e) => `${e.at}|${e.stage}|${e.order?.id}`));
            this.bnTraceKeep(this.bnTraceQueue().filter((e) => !sent.has(`${e.at}|${e.stage}|${e.order?.id}`)));
        } catch {
            // still offline: kept for the next try
        } finally {
            this._bnTraceSending = false;
        }
    },

    async _save_to_server(orders, options) {
        let result;
        try {
            result = await super._save_to_server(...arguments);
        } catch (error) {
            const sent = (orders || []).filter((order) => order && order.data);
            if (sent.length) {
                if (error instanceof ConnectionLostError) {
                    this.bnTraceNote("offline", sent, "The server could not be reached: receipt printed without DN number");
                } else {
                    const message = error?.data?.message || error?.message || String(error);
                    this.bnTraceNote("sync_error", sent, message);
                }
            }
            throw error;
        }
        if (this.bnTraceQueue().length) {
            this.bnSendOrderTrace();
        }
        return result;
    },
});

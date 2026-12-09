/** @odoo-module */

// POS Cheques, offline too.
// The POS keeps this shop's open cheques (pending and bounced) with their
// lines, cheque details and donors, and the orders of this shop that cannot
// be refunded (cheque not cleared). Loaded 3 s after the POS opens, then
// every 5 minutes and each time the popup opens online.
// Offline: the list, search and "Settle Order" use that copy; the server
// gives the cheque back when it receives the return (once, else a note).
// A Re-Deposit made offline is kept with its own reference and sent when the
// connection is back (after the orders are sent, and every minute): sent
// twice, it is applied once.

import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";

const STORE_KEY = "bn_cheque_orders";
const QUEUE_KEY = "bn_offline_redeposit";
const REFRESH_MS = 5 * 60 * 1000; // every 5 minutes
const RETRY_MS = 60000;

function newRedepositRef(sessionId) {
    const d = new Date();
    const two = (n) => String(n).padStart(2, "0");
    const stamp = `${two(d.getFullYear() % 100)}${two(d.getMonth() + 1)}${two(d.getDate())}-${two(d.getHours())}${two(d.getMinutes())}${two(d.getSeconds())}`;
    const random = Math.random().toString(36).slice(2, 6).toUpperCase().padEnd(4, "0");
    return `RDP-${sessionId || 0}-${stamp}-${random}`;
}

const STATUS = { draft: "Pending", bounce: "Bounce", clear: "Cleared", cancel: "Cancelled" };

patch(PosStore.prototype, {
    async _processData() {
        await super._processData(...arguments);
        setTimeout(() => this.bnChequeRefresh(), 3000);
        this._bnChequeTimer = setInterval(() => this.bnChequeRefresh(), REFRESH_MS);
        setTimeout(() => this.bnSyncOfflineRedeposit(), 5000);
        this._bnRedepositTimer = setInterval(() => this.bnSyncOfflineRedeposit(), RETRY_MS);
    },

    async _save_to_server() {
        const result = await super._save_to_server(...arguments);
        this.bnSyncOfflineRedeposit();
        return result;
    },

    bnChequeKept() {
        return this.db.load(STORE_KEY, { orders: [], blocked: [], partners: [], settled_here: [], at: false });
    },

    _bnChequeKeepPartners(partners) {
        const missing = (partners || []).filter((p) => !this.db.get_partner_by_id(p.id));
        if (missing.length) {
            this.db.add_partners(missing);
        }
    },

    /** This shop's open cheques, kept on this POS. False offline. */
    async bnChequeRefresh() {
        if (this._bnChequeNoAccess) {
            return false;
        }
        try {
            const data = await this.env.services.orm.silent.call(
                "pos.order", "bn_pos_cheque_orders", [this.config.id], { session_id: this.pos_session.id });
            // what this POS did offline and the server does not know yet
            const kept = this.bnChequeKept();
            const settledHere = (kept.settled_here || []).filter((id) => data.orders.some((o) => o.id === id));
            const redeposits = this.bnOfflineRedeposit().map((q) => q.order_id);
            for (const order of data.orders) {
                if (settledHere.includes(order.id)) {
                    order.state = "cancel";
                } else if (redeposits.includes(order.id) && order.state === "bounce") {
                    order.state = "draft";
                }
                order.status = STATUS[order.state] || order.status;
            }
            this._bnChequeKeepPartners(data.partners);
            const fresh = { ...data, settled_here: settledHere, at: new Date().toISOString() };
            this.db.save(STORE_KEY, fresh);
            return fresh;
        } catch (error) {
            if (!isConnectionLost(error)) {
                // no POS Cheques access: nothing to keep
                this._bnChequeNoAccess = true;
                clearInterval(this._bnChequeTimer);
            }
            return false;
        }
    },

    _bnChequeSetState(orderId, state) {
        const kept = this.bnChequeKept();
        const order = kept.orders.find((o) => o.id === orderId);
        if (order) {
            order.state = state;
            order.status = STATUS[state] || order.status;
        }
        if (state === "cancel") {
            kept.settled_here = [...new Set([...(kept.settled_here || []), orderId])];
        }
        this.db.save(STORE_KEY, kept);
    },

    /** One page of the open cheques ({orders, total_count, offline}); text: a cheque number. */
    async bnChequeList(offset, limit, text) {
        const orm = this.env.services.orm;
        try {
            const result = text
                ? await orm.silent.call("pos.order", "get_cheque_pos_order_specific", [this.config.id, text])
                : await orm.silent.call("pos.order", "get_cheque_pos_order", [this.config.id, offset, limit]);
            this.bnChequeRefresh();
            return { ...result, offline: false };
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            let orders = this.bnChequeKept().orders.filter((o) => o.state === "draft" || o.state === "bounce");
            if (text) {
                orders = orders.filter((o) => (o.cheque_number || "").trim() === text.trim());
                return { orders, total_count: orders.length, offline: true };
            }
            return { orders: orders.slice(offset, offset + limit), total_count: orders.length, offline: true };
        }
    },

    /** Why this cheque order cannot be settled, or false. */
    async bnChequeSettleRefusal(orderId) {
        try {
            return await this.env.services.orm.silent.call("pos.order", "check_cheque_settle", [orderId]);
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const order = this.bnChequeKept().orders.find((o) => o.id === orderId);
            if (!order) {
                return _t("This cheque is not on this POS (offline): it can be settled once the connection is back.");
            }
            if (order.state === "cancel") {
                return _t("Cheque %s was already settled at this POS.", order.cheque_number || "");
            }
            if (order.state !== "bounce") {
                return _t("Only a bounced cheque can be settled: cheque %s is %s.", order.cheque_number || "", order.status || order.state);
            }
            return false;
        }
    },

    /** The cheque order to give back: {partner_id, lines, bank_name, cheque_number, cheque_date}. */
    async bnChequeOrderRecord(orderId) {
        const orm = this.env.services.orm;
        try {
            const records = await orm.silent.searchRead(
                "pos.order", [["id", "=", orderId]],
                ["name", "partner_id", "lines", "bank_name", "cheque_number", "cheque_date"], { limit: 1 });
            if (!records.length) {
                return null;
            }
            const record = records[0];
            const lines = record.lines.length
                ? await orm.silent.searchRead("pos.order.line", [["id", "in", record.lines]],
                    ["product_id", "qty", "price_subtotal_incl"], {})
                : [];
            return {
                partner_id: record.partner_id && record.partner_id[0],
                bank_name: record.bank_name || "",
                cheque_number: record.cheque_number || "",
                cheque_date: record.cheque_date || "",
                lines: lines.map((l) => ({ product_id: l.product_id && l.product_id[0], qty: l.qty, price_subtotal_incl: l.price_subtotal_incl })),
            };
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const kept = this.bnChequeKept();
            this._bnChequeKeepPartners(kept.partners);
            const order = kept.orders.find((o) => o.id === orderId);
            return order ? {
                partner_id: order.partner_id,
                bank_name: order.bank_name || "",
                cheque_number: order.cheque_number || "",
                cheque_date: order.cheque_date || "",
                lines: order.lines || [],
            } : null;
        }
    },

    /** Settled at this POS: the server gives the cheque back when it gets the return. */
    bnChequeSettledHere(orderId) {
        this._bnChequeSetState(orderId, "cancel");
    },

    // ---------------------------------------------------------- re-deposit

    bnOfflineRedeposit() {
        return this.db.load(QUEUE_KEY, []);
    },

    /** Re-Deposit: on the server, else (offline) kept and sent later. Returns {status, offline, body}. */
    async bnChequeRedeposit(orderId) {
        try {
            await this.env.services.orm.silent.call("pos.order", "redeposite_cheque", [orderId, this.config.id]);
            this.bnChequeRefresh();
            return { status: "success", offline: false };
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const queue = this.bnOfflineRedeposit();
            const order = this.bnChequeKept().orders.find((o) => o.id === orderId);
            if (queue.some((q) => q.order_id === orderId) || (order && order.state !== "bounce")) {
                return { status: "error", offline: true, body: _t("This cheque is already re-deposited on this POS.") };
            }
            const ref = newRedepositRef(this.pos_session.id);
            queue.push({ offline_ref: ref, order_id: orderId, shop: this.config.id, label: order ? order.cheque_number : String(orderId) });
            this.db.save(QUEUE_KEY, queue);
            this._bnChequeSetState(orderId, "draft");
            return { status: "success", offline: true, ref };
        }
    },

    async bnSyncOfflineRedeposit() {
        const queue = this.bnOfflineRedeposit();
        if (!queue.length || this._bnRedepositSyncing) {
            return;
        }
        this._bnRedepositSyncing = true;
        const notification = this.env.services.notification;
        try {
            for (const item of queue) {
                let result;
                try {
                    result = await this.env.services.orm.silent.call(
                        "pos.order", "redeposite_cheque", [item.order_id, item.shop], { offline_ref: item.offline_ref });
                } catch (error) {
                    if (isConnectionLost(error)) {
                        return;
                    }
                    result = { status: "error", body: error.data?.message || error.message || String(error) };
                }
                // done, or no longer possible (the cashier is told why): out of the queue
                this.db.save(QUEUE_KEY, this.bnOfflineRedeposit().filter((q) => q.offline_ref !== item.offline_ref));
                if (result.status === "success") {
                    notification.add(_t("Cheque %s re-deposited (saved offline as %s).", item.label, item.offline_ref), { type: "success" });
                } else {
                    notification.add(
                        _t("The re-deposit of cheque %s made offline (%s) could not be applied: %s", item.label, item.offline_ref, result.body),
                        { type: "danger", sticky: true });
                }
            }
            this.bnChequeRefresh();
        } finally {
            this._bnRedepositSyncing = false;
        }
    },

    // ---------------------------------------------------------- refund

    /** Why this order cannot be refunded (cheque not cleared), or false. */
    async bnChequeRefundRefusal(backendId) {
        try {
            return await this.env.services.orm.silent.call("pos.order", "check_cheque_refund", [[backendId]]);
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const blocked = (this.bnChequeKept().blocked || []).find((b) => b.id === backendId);
            return blocked ? blocked.reason : false;
        }
    },
});

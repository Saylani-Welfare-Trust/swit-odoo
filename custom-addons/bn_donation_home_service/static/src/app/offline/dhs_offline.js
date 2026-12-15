/** @odoo-module */

// Donation Home Service at the POS, offline too.
// Settle: the POS keeps the Home Services this cashier can settle (Gate In)
// and finds one there when the server cannot be reached; the server marks it
// Paid when it receives the order, and the copy here is updated so the same
// one is not settled twice from this POS.
// Create an order: kept on this POS with a reference of its own (printed on
// its provisional receipt) and created when the connection is back (after
// the orders are sent, and every minute). Sent twice, the server returns
// the record the first one made: nothing is doubled.

import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { isConnectionLost, isOfflinePartner } from "@bn_pos_customization/offline/offline_partner";

const STORE_KEY = "bn_dhs_requests";
const QUEUE_KEY = "bn_offline_dhs";
const RETRY_MS = 60000;

/** Printed on the provisional receipt and kept on the record. */
export function newDhsRef(sessionId) {
    const d = new Date();
    const two = (n) => String(n).padStart(2, "0");
    const stamp = `${two(d.getFullYear() % 100)}${two(d.getMonth() + 1)}${two(d.getDate())}-${two(d.getHours())}${two(d.getMinutes())}${two(d.getSeconds())}`;
    const random = Math.random().toString(36).slice(2, 6).toUpperCase().padEnd(4, "0");
    return `DHS-${sessionId || 0}-${stamp}-${random}`;
}

/** The new order as the server reads it; the donor may be one created offline. */
export function dhsPayload(pos, donor, values) {
    const payload = {
        ...values,
        offline_ref: newDhsRef(pos.pos_session.id),
        pos_session_id: pos.pos_session.id,
        donor_id: isOfflinePartner(donor) ? false : donor.id,
    };
    if (isOfflinePartner(donor)) {
        payload.offline_partner = { ref: donor.bn_offline_ref, vals: donor.bn_offline_vals };
    }
    return payload;
}

patch(PosStore.prototype, {
    async _processData() {
        await super._processData(...arguments);
        if (this._dhsCache !== false) {
            setTimeout(() => this.bnDhsRefresh(), 3000);
        } else {
            this.bnKeptStop("bnDhsRefresh");
        }
        // orders created offline before the page was reloaded
        setTimeout(() => this.bnSyncOfflineDhs(), 5000);
        this._bnDhsQueueTimer = setInterval(() => this.bnSyncOfflineDhs(), RETRY_MS);
    },

    // ---------------------------------------------------------- settle

    bnDhsRequests() {
        return this.db.load(STORE_KEY, { requests: [], at: false });
    },

    _bnDhsKeepPartners(partners) {
        const missing = (partners || []).filter((p) => !this.db.get_partner_by_id(p.id));
        if (missing.length) {
            this.db.add_partners(missing);
        }
    },

    /** All the Home Services of this cashier to settle, kept on this POS. */
    async bnDhsRefresh() {
        try {
            const data = await this.env.services.orm.silent.call(
                "donation.home.service", "bn_pos_dhs_requests", [], { session_id: this.pos_session.id });
            if (data.no_access) {
                // no POS access for this program: nothing to keep
                this._dhsCache = false;
                this.bnKeptStop("bnDhsRefresh");
                return;
            }
            this._bnDhsKeepPartners(data.partners);
            this.db.save(STORE_KEY, { requests: data.requests, partners: data.partners, at: new Date().toISOString() });
        } catch (error) {
            if (!isConnectionLost(error)) {
                // no Donation Home Service POS access: nothing to keep
                this._dhsCache = false;
                this.bnKeptStop("bnDhsRefresh");
            }
        }
    },

    /** The Home Service with this number: from the server, else (offline) from this POS. */
    async bnDhsFindRequest(number) {
        number = (number || "").trim();
        try {
            const data = await this.env.services.orm.silent.call(
                "donation.home.service", "bn_pos_dhs_request", [number], { session_id: this.pos_session.id });
            this._bnDhsKeepPartners(data.partners);
            const request = data.requests[0] || false;
            if (request) {
                const kept = this.bnDhsRequests();
                kept.requests = kept.requests.filter((r) => r.id !== request.id).concat([request]);
                this.db.save(STORE_KEY, kept);
            }
            return { request, offline: false };
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const kept = this.bnDhsRequests();
            this._bnDhsKeepPartners(kept.partners);
            const upper = number.toUpperCase();
            const request = kept.requests.find((r) => (r.name || "").trim().toUpperCase() === upper) || false;
            return { request, offline: true };
        }
    },

    /** Settled here: the copy kept on this POS (the server marks the Home Service Paid). */
    bnDhsPaidHere(dhsId) {
        const kept = this.bnDhsRequests();
        const request = kept.requests.find((r) => r.id === dhsId);
        if (request) {
            request.state = "paid";
            this.db.save(STORE_KEY, kept);
        }
    },

    // ---------------------------------------------------------- create

    bnOfflineDhs() {
        return this.db.load(QUEUE_KEY, []);
    },

    /** Keep the new order on this POS until the server has it. */
    bnQueueOfflineDhs(payload, label) {
        const queue = this.bnOfflineDhs();
        queue.push({ payload, label, saved_at: new Date().toISOString(), error: false });
        this.db.save(QUEUE_KEY, queue);
    },

    async bnSyncOfflineDhs() {
        if (this._bnDhsSyncing) {
            return;
        }
        let queue = this.bnOfflineDhs();
        if (!queue.length) {
            return;
        }
        this._bnDhsSyncing = true;
        const orm = this.env.services.orm;
        const notification = this.env.services.notification;
        try {
            for (const item of [...queue]) {
                let result;
                try {
                    result = await orm.silent.call("donation.home.service", "create_dhs_record", [item.payload]);
                } catch (error) {
                    if (isConnectionLost(error)) {
                        return; // still offline: try again later
                    }
                    result = { status: "error", body: error?.data?.message || error?.message || String(error) };
                }
                queue = this.bnOfflineDhs();
                const kept = queue.find((q) => q.payload.offline_ref === item.payload.offline_ref);
                if (result.status === "success") {
                    this.db.save(QUEUE_KEY, queue.filter((q) => q !== kept));
                    if (!result.already) {
                        notification.add(
                            _t("Donation Home Service saved offline (%s) is now created: %s", item.payload.offline_ref, result.name),
                            { type: "info", sticky: true }
                        );
                    }
                } else if (kept && kept.error !== result.body) {
                    // kept on this POS; said once per new reason
                    kept.error = result.body;
                    this.db.save(QUEUE_KEY, queue);
                    notification.add(
                        _t("Donation Home Service of %s, saved offline, could not be created: %s", item.label, result.body),
                        { type: "danger", sticky: true }
                    );
                }
            }
        } finally {
            this._bnDhsSyncing = false;
        }
    },

    async _save_to_server() {
        const result = await super._save_to_server(...arguments);
        // the connection works and the offline donors now exist: send the new orders too
        this.bnSyncOfflineDhs();
        return result;
    },
});

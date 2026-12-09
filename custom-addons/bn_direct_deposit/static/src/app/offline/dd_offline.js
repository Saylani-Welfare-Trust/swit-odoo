/** @odoo-module */

// Direct Deposit at the POS, offline too.
// Deposit banks: kept on this POS (loaded when it opens, refreshed every
// 5 minutes), so the bank can be chosen without a connection.
// A deposit recorded offline is kept on this POS with a reference of its own
// and created when the connection is back (after the orders are sent, and
// every minute). Sent twice, the server returns the deposit the first one
// made: nothing is doubled.

import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { isConnectionLost, isOfflinePartner } from "@bn_pos_customization/offline/offline_partner";

const BANK_KEY = "bn_dd_banks";
const QUEUE_KEY = "bn_offline_dd";
const REFRESH_MS = 5 * 60 * 1000; // every 5 minutes
const RETRY_MS = 60000;

export function newDdRef(sessionId) {
    const d = new Date();
    const two = (n) => String(n).padStart(2, "0");
    const stamp = `${two(d.getFullYear() % 100)}${two(d.getMonth() + 1)}${two(d.getDate())}-${two(d.getHours())}${two(d.getMinutes())}${two(d.getSeconds())}`;
    const random = Math.random().toString(36).slice(2, 6).toUpperCase().padEnd(4, "0");
    return `DD-${sessionId || 0}-${stamp}-${random}`;
}

/** The deposit as the server reads it; the donor may be one created offline. */
export function ddPayload(pos, donor, values) {
    const payload = {
        ...values,
        offline_ref: newDdRef(pos.pos_session.id),
        pos_session_id: pos.pos_session.id,
        donor_id: isOfflinePartner(donor) ? false : donor && donor.id,
    };
    if (isOfflinePartner(donor)) {
        payload.offline_partner = { ref: donor.bn_offline_ref, vals: donor.bn_offline_vals };
    }
    return payload;
}

patch(PosStore.prototype, {
    async _processData() {
        await super._processData(...arguments);
        setTimeout(() => this.bnDdRefreshBanks(), 3000);
        this._bnDdBankTimer = setInterval(() => this.bnDdRefreshBanks(), REFRESH_MS);
        setTimeout(() => this.bnSyncOfflineDd(), 6000);
        this._bnDdQueueTimer = setInterval(() => this.bnSyncOfflineDd(), RETRY_MS);
    },

    // ---------------------------------------------------------- banks

    /** The deposit banks kept on this POS. */
    bnDdBanks() {
        return this.db.load(BANK_KEY, []);
    },

    /** Fresh from the server, else (offline) the ones kept on this POS. */
    async bnDdRefreshBanks() {
        try {
            const banks = await this.env.services.orm.silent.call("direct.deposit", "get_bank_list", [[]]);
            this.db.save(BANK_KEY, banks);
            return banks;
        } catch (error) {
            if (!isConnectionLost(error)) {
                // no Direct Deposit access: nothing to keep
                clearInterval(this._bnDdBankTimer);
            }
            return this.bnDdBanks();
        }
    },

    // ---------------------------------------------------------- deposits

    bnOfflineDd() {
        return this.db.load(QUEUE_KEY, []);
    },

    bnQueueOfflineDd(payload, label) {
        const queue = this.bnOfflineDd();
        queue.push({ payload, label, saved_at: new Date().toISOString(), error: false });
        this.db.save(QUEUE_KEY, queue);
    },

    async bnSyncOfflineDd() {
        if (this._bnDdSyncing) {
            return;
        }
        let queue = this.bnOfflineDd();
        if (!queue.length) {
            return;
        }
        this._bnDdSyncing = true;
        const orm = this.env.services.orm;
        const notification = this.env.services.notification;
        try {
            for (const item of [...queue]) {
                let result;
                try {
                    result = await orm.silent.call("direct.deposit", "create_dd_record", [item.payload]);
                } catch (error) {
                    if (isConnectionLost(error)) {
                        return; // still offline: try again later
                    }
                    result = { status: "error", body: error?.data?.message || error?.message || String(error) };
                }
                queue = this.bnOfflineDd();
                const kept = queue.find((q) => q.payload.offline_ref === item.payload.offline_ref);
                if (result.status === "success") {
                    this.db.save(QUEUE_KEY, queue.filter((q) => q !== kept));
                    if (!result.already) {
                        notification.add(
                            _t("Direct Deposit saved offline (%s) is now recorded: %s", item.payload.offline_ref, result.name || ""),
                            { type: "info", sticky: true }
                        );
                    }
                } else if (kept && kept.error !== result.body) {
                    // kept on this POS (e.g. the reference was used meanwhile); said once per new reason
                    kept.error = result.body;
                    this.db.save(QUEUE_KEY, queue);
                    notification.add(
                        _t("Direct Deposit of %s, saved offline, could not be recorded: %s", item.label, result.body),
                        { type: "danger", sticky: true }
                    );
                }
            }
        } finally {
            this._bnDdSyncing = false;
        }
    },

    async _save_to_server() {
        const result = await super._save_to_server(...arguments);
        this.bnSyncOfflineDd();
        return result;
    },
});

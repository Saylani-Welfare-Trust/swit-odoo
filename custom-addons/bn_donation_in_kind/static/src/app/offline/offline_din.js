/** @odoo-module */

// Donations in kind saved while the POS is offline.
// The form is kept in the browser with a reference of its own and sent when
// the connection is back (after the orders are sent, and every minute). Sent
// twice, the server returns the record the first one made: nothing is doubled.
// A donor created offline travels with it (see bn_pos_customization).

import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { isConnectionLost, isOfflinePartner } from "@bn_pos_customization/offline/offline_partner";

const STORE_KEY = "bn_offline_din";
const RETRY_MS = 60000;

/** Printed on the receipt and kept on the record: short enough to read out. */
export function newDinRef(sessionId) {
    const d = new Date();
    const two = (n) => String(n).padStart(2, "0");
    const stamp = `${two(d.getFullYear() % 100)}${two(d.getMonth() + 1)}${two(d.getDate())}-${two(d.getHours())}${two(d.getMinutes())}${two(d.getSeconds())}`;
    const random = Math.random().toString(36).slice(2, 6).toUpperCase().padEnd(4, "0");
    return `DIN-${sessionId || 0}-${stamp}-${random}`;
}

/** The form as the server reads it; the donor may be one created offline. */
export function dinPayload(pos, donor, favor, lines) {
    const payload = {
        offline_ref: newDinRef(pos.pos_session.id),
        pos_session_id: pos.pos_session.id,
        donor_id: isOfflinePartner(donor) ? false : donor.id,
        favor: favor || false,
        lines,
    };
    if (isOfflinePartner(donor)) {
        payload.offline_partner = { ref: donor.bn_offline_ref, vals: donor.bn_offline_vals };
    }
    return payload;
}

patch(PosStore.prototype, {
    async _processData() {
        await super._processData(...arguments);
        // forms saved offline before the page was reloaded
        setTimeout(() => this.bnSyncOfflineDin(), 5000);
        this._bnDinTimer = setInterval(() => this.bnSyncOfflineDin(), RETRY_MS);
    },

    bnOfflineDin() {
        return this.db.load(STORE_KEY, []);
    },

    /** Keep the form on this POS until the server has it. */
    bnQueueOfflineDin(payload, label) {
        const queue = this.bnOfflineDin();
        queue.push({ payload, label, saved_at: new Date().toISOString(), error: false });
        this.db.save(STORE_KEY, queue);
    },

    async bnSyncOfflineDin() {
        if (this._bnDinSyncing) {
            return;
        }
        let queue = this.bnOfflineDin();
        if (!queue.length) {
            return;
        }
        this._bnDinSyncing = true;
        const orm = this.env.services.orm;
        const notification = this.env.services.notification;
        try {
            for (const item of [...queue]) {
                let result;
                try {
                    result = await orm.silent.call("donation.in.kind", "create_din_record", [item.payload]);
                } catch (error) {
                    if (isConnectionLost(error)) {
                        return; // still offline: try again later
                    }
                    result = { status: "error", body: error?.data?.message || error?.message || String(error) };
                }
                queue = this.bnOfflineDin();
                const kept = queue.find((q) => q.payload.offline_ref === item.payload.offline_ref);
                if (result.status === "success") {
                    this.db.save(STORE_KEY, queue.filter((q) => q !== kept));
                    if (!result.already) {
                        notification.add(_t("Donation In Kind saved offline is now recorded: %s", result.origin), {
                            type: "info",
                        });
                    }
                } else if (kept && kept.error !== result.body) {
                    // kept on this POS; said once per new reason
                    kept.error = result.body;
                    this.db.save(STORE_KEY, queue);
                    notification.add(
                        _t("Donation In Kind of %s, saved offline, could not be recorded: %s", item.label, result.body),
                        { type: "danger", sticky: true }
                    );
                }
            }
        } finally {
            this._bnDinSyncing = false;
        }
    },

    async _save_to_server() {
        const result = await super._save_to_server(...arguments);
        // the connection works and the offline donors now exist: send the forms too
        this.bnSyncOfflineDin();
        return result;
    },
});

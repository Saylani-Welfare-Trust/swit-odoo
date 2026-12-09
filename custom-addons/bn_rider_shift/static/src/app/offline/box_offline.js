/** @odoo-module */

// Donation Box at the POS, offline too.
// The POS keeps the open collections this cashier may close (Branch / Site
// rules apply), each already checked by the server (its donor, or why it
// cannot be closed), with their riders and donors. Loaded 3 s after the POS
// opens, then every 5 minutes and each time the popup opens online.
// Offline, the list and the check use that copy. The server closes the box
// when it receives the paid order (once); here the copy is marked Paid after
// payment, so the same POS cannot take the box twice.

import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";

const STORE_KEY = "bn_box_collections";
const REFRESH_MS = 5 * 60 * 1000; // every 5 minutes

/** The same checks as key.issuance._check_donation_box, on the kept copy. */
export function checkKeptBox(entry, payload) {
    if (!entry) {
        return {
            status: "error",
            body: _t(
                "The collection of %s is not on this POS (offline): it can be taken once the connection is back.",
                payload.box_no || ""
            ),
        };
    }
    if (entry.state === "paid") {
        return { status: "error", body: _t("The collection of %s is already paid.", payload.box_no || "") };
    }
    if (entry.error) {
        return { status: "error", body: entry.error };
    }
    if (Math.abs((parseFloat(payload.amount) || 0) - (entry.amount || 0)) >= 0.005) {
        return {
            status: "error",
            body: _t("Please enter the correct amount collected against %s", payload.box_no || ""),
        };
    }
    return { status: "success", donor_id: entry.donor_id || false };
}

patch(PosStore.prototype, {
    async _processData() {
        await super._processData(...arguments);
        setTimeout(() => this.bnBoxRefresh(), 3000);
        this._bnBoxTimer = setInterval(() => this.bnBoxRefresh(), REFRESH_MS);
    },

    bnBoxKept() {
        return this.db.load(STORE_KEY, { collections: [], riders: [], partners: [], at: false });
    },

    _bnBoxKeepPartners(partners) {
        const missing = (partners || []).filter((p) => !this.db.get_partner_by_id(p.id));
        if (missing.length) {
            this.db.add_partners(missing);
        }
    },

    /** The open collections of this cashier, kept on this POS. False offline. */
    async bnBoxRefresh() {
        if (this._bnBoxNoAccess) {
            return false;
        }
        try {
            const data = await this.env.services.orm.silent.call(
                "rider.collection", "bn_pos_box_collections", [], { session_id: this.pos_session.id });
            // a box paid here but not yet closed on the server stays Paid here
            const paidHere = new Set((this.bnBoxKept().paid_here || []));
            for (const entry of data.collections) {
                if (paidHere.has(entry.id)) {
                    entry.state = "paid";
                }
            }
            this._bnBoxKeepPartners(data.partners);
            // closed on the server since: no longer listed, no longer remembered
            const stillOpen = [...paidHere].filter((id) => data.collections.some((c) => c.id === id));
            const kept = { ...data, paid_here: stillOpen, at: new Date().toISOString() };
            this.db.save(STORE_KEY, kept);
            return kept;
        } catch (error) {
            if (!isConnectionLost(error)) {
                // no Donation Box POS access: nothing to keep
                this._bnBoxNoAccess = true;
                clearInterval(this._bnBoxTimer);
                return false;
            }
            return false;
        }
    },

    /** {collections, riders, offline}: fresh from the server, else the copy. */
    async bnBoxList() {
        const fresh = await this.bnBoxRefresh();
        const kept = fresh || this.bnBoxKept();
        this._bnBoxKeepPartners(kept.partners);
        return {
            collections: kept.collections.filter((c) => c.state !== "paid"),
            riders: kept.riders,
            offline: !fresh,
            at: kept.at,
        };
    },

    /** Check a box before taking it: on the server, else (offline) on the copy. */
    async bnBoxCheck(payload) {
        try {
            return await this.env.services.orm.silent.call("key.issuance", "set_donation_amount", [
                { ...payload, check_validation: true },
            ]);
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const kept = this.bnBoxKept();
            this._bnBoxKeepPartners(kept.partners);
            const entry = kept.collections.find((c) => c.id === payload.collection_id);
            return { ...checkKeptBox(entry, payload), offline: true };
        }
    },

    /** Paid on this POS: the server closes the box when it gets the order. */
    bnBoxPaidHere(collectionId) {
        const kept = this.bnBoxKept();
        const entry = kept.collections.find((c) => c.id === collectionId);
        if (entry) {
            entry.state = "paid";
        }
        kept.paid_here = [...new Set([...(kept.paid_here || []), collectionId])];
        this.db.save(STORE_KEY, kept);
    },
});

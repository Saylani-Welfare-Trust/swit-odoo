/** @odoo-module */

// Medical Equipment at the POS, offline too.
// The POS keeps the requests the cashier can take a security deposit for or
// settle, and finds a request there when the server cannot be reached.
// Online, a request is always read fresh from the server. The payment is
// applied to the request by the server when it receives the order, so an
// order saved offline updates its request once it is sent; until then the
// copy here is updated, so the same request is not paid twice from this POS.

import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";

const STORE_KEY = "bn_me_requests";

patch(PosStore.prototype, {
    async _processData() {
        await super._processData(...arguments);
        if (this._meCache !== false) {
            setTimeout(() => this.bnMeRefresh(), 3000);
        } else {
            this.bnKeptStop("bnMeRefresh");
        }
    },

    bnMeRequests() {
        return this.db.load(STORE_KEY, { requests: [], at: false });
    },

    _bnMeKeepPartners(partners) {
        const missing = (partners || []).filter((p) => !this.db.get_partner_by_id(p.id));
        if (missing.length) {
            this.db.add_partners(missing);
        }
    },

    /** All the requests of this cashier, kept on this POS. */
    async bnMeRefresh() {
        try {
            const data = await this.env.services.orm.silent.call(
                "medical.equipment", "bn_pos_me_requests", [], { session_id: this.pos_session.id });
            if (data.no_access) {
                // no POS access for this program: nothing to keep
                this._meCache = false;
                this.bnKeptStop("bnMeRefresh");
                return;
            }
            this._bnMeKeepPartners(data.partners);
            this.db.save(STORE_KEY, { requests: data.requests, partners: data.partners, at: new Date().toISOString() });
        } catch (error) {
            if (!isConnectionLost(error)) {
                // no Medical Equipment POS access: nothing to keep
                this._meCache = false;
                this.bnKeptStop("bnMeRefresh");
            }
        }
    },

    /**
     * The request with this number: from the server, else (offline) from this POS.
     * Returns {request, offline} or {request: false, offline}.
     */
    async bnMeFindRequest(number) {
        number = (number || "").trim();
        try {
            const data = await this.env.services.orm.silent.call(
                "medical.equipment", "bn_pos_me_request", [number], { session_id: this.pos_session.id });
            this._bnMeKeepPartners(data.partners);
            const request = data.requests[0] || false;
            if (request) {
                this._bnMeStore(request);
            }
            return { request, offline: false };
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const kept = this.bnMeRequests();
            this._bnMeKeepPartners(kept.partners);
            const upper = number.toUpperCase();
            const request = kept.requests.find((r) => (r.name || "").trim().toUpperCase() === upper) || false;
            return { request, offline: true };
        }
    },

    _bnMeStore(request) {
        const kept = this.bnMeRequests();
        kept.requests = kept.requests.filter((r) => r.id !== request.id).concat([request]);
        this.db.save(STORE_KEY, kept);
    },

    /** What this order paid, on the copy kept here (the server applies it to the request). */
    bnMePaidHere(meData, byCheque) {
        const kept = this.bnMeRequests();
        const id = meData.equipment_id || meData.medical_equipment_id;
        const request = kept.requests.find((r) => r.id === id);
        if (!request) {
            return;
        }
        if (meData.equipment_id) {
            // settled: as pos.order._apply_medical_equipment_payment does
            if (request.state === "donate") {
                request.remaining_amount = 0;
            } else if (request.state === "sd_received") {
                request.state = "payment_received";
            } else if (request.state === "refund") {
                request.state = "payment_return";
            }
        } else {
            // security deposit: paid (cash), or waiting for its cheque
            request.deposit = { ...(request.deposit || {}), state: byCheque ? "pending" : "paid" };
            if (!byCheque) {
                request.state = "sd_received";
            }
        }
        this.db.save(STORE_KEY, kept);
    },
});

/** @odoo-module */

// Welfare Pay and Return at the POS, offline too.
// The POS keeps the requests the cashier can pay or take a return for, and
// finds a request there when the server cannot be reached. Online, a request
// is always read fresh from the server. The payment / return is applied to the
// request by the server when it receives the order, so an order saved offline
// updates its request once it is sent; until then the copy here is updated, so
// the same lines are not paid twice from this POS.

import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";

const STORE_KEY = "bn_wf_requests";

patch(PosStore.prototype, {
    async _processData() {
        await super._processData(...arguments);
        if (this._wfCache !== false) {
            setTimeout(() => this.bnWfRefresh(), 3000);
        } else {
            this.bnKeptStop("bnWfRefresh");
        }
    },

    bnWfRequests() {
        return this.db.load(STORE_KEY, { requests: [], at: false });
    },

    _bnWfKeepPartners(partners) {
        const missing = (partners || []).filter((p) => !this.db.get_partner_by_id(p.id));
        if (missing.length) {
            this.db.add_partners(missing);
        }
    },

    /** All the requests of this cashier, kept on this POS. */
    async bnWfRefresh() {
        try {
            const data = await this.env.services.orm.silent.call(
                "welfare", "bn_pos_wf_requests", [], { session_id: this.pos_session.id });
            if (data.no_access) {
                // no POS access for this program: nothing to keep
                this._wfCache = false;
                this.bnKeptStop("bnWfRefresh");
                return;
            }
            this._bnWfKeepPartners(data.partners);
            this.db.save(STORE_KEY, { requests: data.requests, partners: data.partners, at: new Date().toISOString() });
        } catch (error) {
            if (!isConnectionLost(error)) {
                // no Welfare POS access: nothing to keep
                this._wfCache = false;
                this.bnKeptStop("bnWfRefresh");
            }
        }
    },

    /**
     * The request with this number (or old system id): from the server, else
     * (offline) from this POS. Returns {request, offline}.
     */
    async bnWfFindRequest(number) {
        number = (number || "").trim();
        try {
            const data = await this.env.services.orm.silent.call(
                "welfare", "bn_pos_wf_request", [number], { session_id: this.pos_session.id });
            this._bnWfKeepPartners(data.partners);
            const request = data.requests[0] || false;
            if (request) {
                this._bnWfStore(request);
            }
            return { request, offline: false };
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const kept = this.bnWfRequests();
            this._bnWfKeepPartners(kept.partners);
            const upper = number.toUpperCase();
            const same = (value) => (value || "").trim().toUpperCase() === upper;
            const request = kept.requests.find((r) => same(r.name) || same(r.old_system_id)) || false;
            return { request, offline: true };
        }
    },

    _bnWfStore(request) {
        const kept = this.bnWfRequests();
        kept.requests = kept.requests.filter((r) => r.id !== request.id).concat([request]);
        this.db.save(STORE_KEY, kept);
    },

    /** What this order paid / took back, on the copy kept here (the server applies it to the request). */
    bnWfPaidHere(extraData) {
        const kept = this.bnWfRequests();
        const find = (id, number) => kept.requests.find((r) => r.id === id || (number && r.name === number));
        const wf = extraData.welfare;
        if (wf && wf.is_welfare_order) {
            const request = find(wf.welfare_id, wf.record_number);
            if (request) {
                const ids = ((wf.is_recurring ? wf.recurring_line_ids : wf.welfare_line_ids) || []).map((l) => l.id);
                for (const line of wf.is_recurring ? request.recurring_lines : request.lines) {
                    if (ids.includes(line.id)) {
                        line.state = line.payment_type === "assigned_officer" ? "collected" : "disbursed";
                    } else if ((wf.removed_hod_line_ids || []).includes(line.id)) {
                        line.state = "cancel";
                    }
                }
            }
        }
        const ret = extraData.welfare_return;
        if (ret) {
            const request = find(null, ret.record_number);
            if (request) {
                const ids = (ret.line_ids || []).map((l) => l.id);
                for (const line of ret.return_type === "recurring" ? request.recurring_lines : request.lines) {
                    if (ids.includes(line.id)) {
                        line.state = "return";
                    }
                }
                request.state = "return";
            }
        }
        this.db.save(STORE_KEY, kept);
    },
});

/** @odoo-module */

// Donors created while the POS is offline.
// The donor gets a temporary (negative) id and is kept in the browser. Its
// details travel with each of its orders: when the orders reach the server,
// the server creates the contact (or finds the person already registered with
// the same mobile / CNIC) and the POS swaps in the real contact.

import { _t } from "@web/core/l10n/translation";
import { ConnectionLostError } from "@web/core/network/rpc_service";
import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { Order } from "@point_of_sale/app/store/models";
import { PartnerListScreen } from "@point_of_sale/app/screens/partner_list/partner_list";
import { PosDB } from "@point_of_sale/app/store/db";

const STORE_KEY = "bn_offline_partners";

export function isConnectionLost(error) {
    return error instanceof ConnectionLostError || error?.name === "ConnectionLostError";
}

export function isOfflinePartner(partner) {
    return Boolean(partner && typeof partner.id === "number" && partner.id < 0);
}

/** Donors loaded on this POS with the same mobile (individual) or mobile / CNIC (corporate). */
export function localDuplicates(pos, { donor_type, mobile, cnic_no, partnerId }) {
    const tag = donor_type === "coorporate" ? "coorporate / institute" : "individual";
    return Object.values(pos.db.partner_by_id || {})
        .filter((partner) => {
            if (partner.id === partnerId) {
                return false;
            }
            const tags = (partner.categories || "").split(",").map((c) => c.trim().toLowerCase());
            if (!tags.includes("donor") || !tags.includes(tag)) {
                return false;
            }
            const sameMobile = mobile && partner.mobile === mobile;
            const sameCnic = donor_type === "coorporate" && cnic_no && partner.cnic_no === cnic_no;
            return sameMobile || sameCnic;
        })
        .map((partner) => partner.id);
}

function newRef() {
    const random = Math.random().toString(36).slice(2, 10);
    return `${odoo.pos_session_id || 0}-${Date.now()}-${random}`;
}

patch(PosStore.prototype, {
    async _processData(loadedData) {
        await super._processData(...arguments);
        // donors created offline before the page was reloaded
        const pending = this.db.load(STORE_KEY, []);
        if (pending.length) {
            this.addPartners(pending);
        }
    },

    /**
     * Keep a donor on this POS until the server has it.
     * ``kind`` "patient" (Medical & Health POS): the server registers a patient instead of a donor,
     * with ``categories`` its tags on this POS and ``extra`` other fields shown here.
     */
    bnSaveOfflinePartner(changes, { kind = false, categories = false, extra = {} } = {}) {
        const pending = this.db.load(STORE_KEY, []);
        const existing = changes.id && pending.find((p) => p.id === changes.id);
        const vals = { ...(existing ? existing.bn_offline_vals : {}), ...changes };
        delete vals.id;
        const donorTag = vals.donor_type === "coorporate" ? "Coorporate / Institute" : "Individual";
        // the donor form sends the phone code of the country
        const country = vals.country_code_id
            ? this.countries?.find((c) => String(c.phone_code) === String(vals.country_code_id))
            : false;
        const partner = {
            ...(existing || {}),
            id: existing ? existing.id : -Date.now(),
            name: vals.name,
            mobile: vals.mobile || false,
            phone: vals.phone || false,
            email: vals.email || false,
            cnic_no: vals.cnic_no || false,
            categories: categories || (existing && existing.bn_offline_kind ? existing.categories : `Donor, ${donorTag}`),
            country_id: country ? [country.id, country.name] : false,
            address: "",
            write_date: false,
            bn_offline_ref: existing ? existing.bn_offline_ref : newRef(),
            bn_offline_vals: vals,
            bn_offline_kind: kind || (existing ? existing.bn_offline_kind : false) || false,
            ...extra,
        };
        const others = pending.filter((p) => p.id !== partner.id);
        this.db.save(STORE_KEY, [...others, partner]);
        const known = this.db.get_partner_by_id(partner.id);
        if (known) {
            Object.assign(known, partner);
        } else {
            this.addPartners([partner]);
        }
        return this.db.get_partner_by_id(partner.id) || partner;
    },

    /** The server created the donors: forget the temporary ones, load the real contacts. */
    async bnOfflinePartnersSynced(created) {
        if (!created.length) {
            return;
        }
        const refs = new Set(created.map((c) => c.ref));
        const pending = this.db.load(STORE_KEY, []);
        const synced = pending.filter((p) => refs.has(p.bn_offline_ref));
        this.db.save(STORE_KEY, pending.filter((p) => !refs.has(p.bn_offline_ref)));
        const ids = created.map((c) => c.id).filter(Boolean);
        try {
            if (ids.length) {
                await this._loadPartners(ids);
            }
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            return;
        }
        // open orders still on a temporary donor take the real contact
        for (const temp of synced) {
            const real = created.find((c) => c.ref === temp.bn_offline_ref);
            const partner = real && real.id && this.db.get_partner_by_id(real.id);
            if (!partner) {
                continue;
            }
            for (const order of this.get_order_list()) {
                if (order.get_partner()?.id === temp.id && !order.finalized) {
                    order.set_partner(partner);
                }
            }
        }
    },

    async _save_to_server(orders, options) {
        const result = await super._save_to_server(...arguments);
        const created = (result || []).map((r) => r.bn_offline_partner).filter(Boolean);
        if (created.length) {
            this.bnOfflinePartnersSynced(created);
        }
        return result;
    },
});

patch(PosDB.prototype, {
    search_partner(query) {
        // the search index only reads positive ids: add the donors waiting for the server
        const results = super.search_partner(...arguments);
        const needle = (query || "").trim().toLowerCase();
        if (!needle) {
            return results;
        }
        const offline = Object.values(this.partner_by_id).filter(
            (partner) =>
                isOfflinePartner(partner) &&
                [partner.name, partner.mobile, partner.cnic_no, partner.email].some((value) =>
                    (value || "").toString().toLowerCase().includes(needle)
                )
        );
        return [...offline, ...results];
    },
});

patch(Order.prototype, {
    init_from_JSON(json) {
        // an order saved offline with its offline donor: the donor comes back with it
        const info = json.bn_offline_partner;
        if (info && info.record && !this.pos.db.get_partner_by_id(json.partner_id)) {
            this.pos.addPartners([info.record]);
        }
        super.init_from_JSON(...arguments);
    },

    export_as_JSON() {
        const json = super.export_as_JSON(...arguments);
        const partner = this.get_partner();
        if (isOfflinePartner(partner)) {
            json.bn_offline_partner = {
                ref: partner.bn_offline_ref,
                vals: partner.bn_offline_vals,
                kind: partner.bn_offline_kind || false,
                record: { ...partner },
            };
        }
        return json;
    },
});

patch(PartnerListScreen.prototype, {
    async saveChanges(processedChanges) {
        if (isOfflinePartner({ id: processedChanges.id })) {
            // a donor still waiting for the server: change it on this POS
            return this._bnSaveOffline(processedChanges);
        }
        try {
            return await super.saveChanges(...arguments);
        } catch (error) {
            if (!isConnectionLost(error) || processedChanges.id) {
                throw error;
            }
            return this._bnSaveOffline(processedChanges);
        }
    },

    _bnSaveOffline(processedChanges) {
        const partner = this.pos.bnSaveOfflinePartner(processedChanges);
        this.state.selectedPartner = partner;
        this.env.services.notification.add(
            _t("You are offline: the donor is saved on this POS and will be created when the connection is back."),
            { type: "warning" }
        );
        this.confirm();
    },
});

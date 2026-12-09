/** @odoo-module */

// Medical & Health counter, offline too.
// The counter keeps the approved prescriptions waiting for their bill (with
// their patients) and the doctors with their products. Loaded 3 s after the
// POS opens, then every 5 minutes and each time it is asked online.
// Offline, choosing a patient offers their prescriptions from that copy, the
// Prescriptions list searches it, and Approve lists the doctors from it.
// A prescription billed here is no longer offered by this POS; the server
// bills it when the order arrives (billed twice: kept, with a note).

import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";

const STORE_KEY = "bn_medical_offline";
const REFRESH_MS = 5 * 60 * 1000; // every 5 minutes

/** The same search as pos_get_medical_prescriptions, on the kept copy. */
export function filterKeptPrescriptions(prescriptions, { partnerId = false, term = "" } = {}) {
    const needle = (term || "").trim().toLowerCase();
    return prescriptions.filter((prescription) => {
        const partner = prescription.partner || {};
        if (partnerId && partner.id !== partnerId) {
            return false;
        }
        if (!needle) {
            return true;
        }
        return [prescription.name, partner.name, partner.mobile, partner.cnic_no, partner.primary_registration_id]
            .some((value) => typeof value === "string" && value.toLowerCase().includes(needle));
    });
}

/** The doctors listed on all these products, as pos_get_medical_doctors. */
export function keptDoctorsFor(doctors, productIds) {
    if (!productIds.length) {
        return [];
    }
    return doctors
        .filter((doctor) => productIds.every((id) => (doctor.product_ids || []).includes(id)))
        .map((doctor) => ({ id: doctor.id, name: doctor.name }));
}

patch(PosStore.prototype, {
    async _processData() {
        await super._processData(...arguments);
        if (this.config.is_medical_pos) {
            setTimeout(() => this.bnMedicalRefresh(), 3000);
            this._bnMedicalTimer = setInterval(() => this.bnMedicalRefresh(), REFRESH_MS);
        }
    },

    bnMedicalKept() {
        return this.db.load(STORE_KEY, { prescriptions: [], doctors: [], billed_here: [], at: false });
    },

    /** The approved prescriptions and doctors, kept on this POS. False offline. */
    async bnMedicalRefresh() {
        if (this._bnMedicalNoAccess) {
            return false;
        }
        try {
            const data = await this.env.services.orm.silent.call(
                "pos.session", "pos_medical_offline_data", [[this.pos_session.id]]);
            // billed here but not yet received by the server: still not offered
            const billedHere = (this.bnMedicalKept().billed_here || [])
                .filter((id) => data.prescriptions.some((p) => p.id === id));
            const kept = { ...data, billed_here: billedHere, at: new Date().toISOString() };
            this.db.save(STORE_KEY, kept);
            return kept;
        } catch (error) {
            if (!isConnectionLost(error)) {
                this._bnMedicalNoAccess = true;
                clearInterval(this._bnMedicalTimer);
            }
            return false;
        }
    },

    _bnMedicalOpenPrescriptions() {
        const kept = this.bnMedicalKept();
        const billed = new Set(kept.billed_here || []);
        return kept.prescriptions.filter((p) => !billed.has(p.id));
    },

    /** Approved prescriptions: on the server, else (offline) from the copy. */
    async bnMedicalPrescriptions({ partnerId = false, term = "" } = {}) {
        try {
            const result = await this.env.services.orm.silent.call(
                "pos.session", "pos_get_medical_prescriptions", [[this.pos_session.id], partnerId, term]);
            const billed = new Set(this.bnMedicalKept().billed_here || []);
            return result.filter((p) => !billed.has(p.id));
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            const found = filterKeptPrescriptions(this._bnMedicalOpenPrescriptions(), { partnerId, term });
            const partners = found.map((p) => p.partner).filter((p) => p && !this.db.get_partner_by_id(p.id));
            if (partners.length) {
                this.db.add_partners(partners);
            }
            return found;
        }
    },

    /** The doctors listed on all these products: on the server, else from the copy. */
    async bnMedicalDoctors(productIds) {
        try {
            return await this.env.services.orm.silent.call(
                "pos.session", "pos_get_medical_doctors", [[this.pos_session.id], productIds]);
        } catch (error) {
            if (!isConnectionLost(error)) {
                throw error;
            }
            return keptDoctorsFor(this.bnMedicalKept().doctors || [], productIds);
        }
    },

    /** Billed at this POS: not offered again until the server has it. */
    bnMedicalBilledHere(prescriptionId) {
        const kept = this.bnMedicalKept();
        kept.billed_here = [...new Set([...(kept.billed_here || []), prescriptionId])];
        this.db.save(STORE_KEY, kept);
    },
});

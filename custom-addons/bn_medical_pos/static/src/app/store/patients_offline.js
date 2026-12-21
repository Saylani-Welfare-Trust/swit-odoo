/** @odoo-module */

// Patients on a Medical & Health counter, offline too.
// The counter keeps the patients (the latest changed ones when it opens, then
// those changed since at each refresh of the kept copies), so they can be
// found while the server cannot be reached. A patient registered offline is
// kept on this counter with a temporary id and travels with its orders: the
// server registers the patient when it receives the first one (the person
// already known by CNIC or mobile becomes the patient, not a duplicate) and the
// counter swaps in the real contact.

import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";

// pages read at one refresh at most (each page is MEDICAL_PATIENTS_PAGE patients on the server)
const MAX_PAGES = 20;

patch(PosStore.prototype, {
    async _processData() {
        await super._processData(...arguments);
        if (this.config.is_medical_pos) {
            setTimeout(() => this.bnMhPatientsRefresh(), 4000);
        } else {
            this.bnKeptStop("bnMhPatientsRefresh");
        }
    },

    /** The patients changed since the last refresh, added to this counter. */
    async bnMhPatientsRefresh() {
        let since = this._bnMhPatientsSince || false;
        try {
            for (let page = 0; page < MAX_PAGES; page++) {
                const data = await this.env.services.orm.silent.call(
                    "pos.session", "mh_kept_patients", [[this.pos_session.id], since]);
                if (data.patients.length) {
                    this.addPartners(data.patients);
                }
                since = data.since || since;
                this._bnMhPatientsSince = since;
                if (!data.more) {
                    break;
                }
            }
        } catch (error) {
            if (!isConnectionLost(error)) {
                this.bnKeptStop("bnMhPatientsRefresh");
            }
        }
    },
});

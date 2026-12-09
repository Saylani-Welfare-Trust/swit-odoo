/** @odoo-module **/

// Cheque banks (Master Setup > Banks) kept on this POS, so a cheque can be
// taken offline too: loaded when the POS opens, refreshed every 5 minutes
// and each time the cheque popup opens; offline, the kept list is used.

import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";

const BANK_KEY = "pos_bank_list";
const REFRESH_MS = 5 * 60 * 1000; // every 5 minutes

patch(PosStore.prototype, {
    async after_load_server_data() {
        const res = await super.after_load_server_data(...arguments);
        // not awaited: a slow or missing connection does not hold the POS
        this.bnRefreshChequeBanks();
        this._bnChequeBankTimer = setInterval(() => this.bnRefreshChequeBanks(), REFRESH_MS);
        return res;
    },

    /** The cheque banks kept on this POS. */
    bnChequeBanks() {
        try {
            return JSON.parse(localStorage.getItem(BANK_KEY) || "[]");
        } catch {
            return [];
        }
    },

    /** Fresh from the server, else (offline) the ones kept on this POS. */
    async bnRefreshChequeBanks() {
        try {
            const banks = await this.env.services.orm.silent.call("bank", "get_banks", []);
            try {
                localStorage.setItem(BANK_KEY, JSON.stringify(banks));
            } catch {
                // storage full: the list still shows now
            }
            return banks;
        } catch {
            return this.bnChequeBanks();
        }
    },
});

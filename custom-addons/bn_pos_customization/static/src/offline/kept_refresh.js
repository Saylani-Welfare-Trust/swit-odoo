/** @odoo-module */
// Kept copies (offline): each program keeps on this POS what it needs to work
// offline, loaded when the POS opens and refreshed every few minutes: the
// POS setting "Offline Records > Refresh Every" (5 minutes by default). When
// the connection comes back (the POS was disconnected and its orders are sent
// again), all of them are refreshed at once, so the POS does not keep showing
// what was paid, settled or changed meanwhile until the next refresh.
// "Back" is when the device's network returns, or when orders kept on this POS
// are sent again after the server could not be reached.
//
// Orders saved offline: Odoo sends them again only with the next order, a
// click on the sync icon or at closing. Here they are also sent as soon as
// the device's network returns, and retried every minute while the POS is
// disconnected (e.g. the server, not the network, was down).
import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";

const RETRY_MS = 60000;
const DEFAULT_REFRESH_MINUTES = 5;

// the refresh of each program's kept copy, when its module is installed
const KEPT_REFRESHES = [
    "bnMeRefresh", // Medical Equipment requests
    "bnWfRefresh", // Welfare requests
    "bnMfRefresh", // Microfinance loans
    "bnDhsRefresh", // Donation Home Service requests
    "bnMedicalRefresh", // Medical prescriptions and doctors
    "bnChequeRefresh", // cheques (pending / bounced)
    "bnQurbaniRefresh", // Qurbani slots and days
    "bnBoxRefresh", // Donation Box collections
    "bnDdRefreshBanks", // Direct Deposit banks
    "bnRefreshChequeBanks", // cheque banks
    "bnOcRefresh", // Advance Donation open contracts
    "bnMhPatientsRefresh", // Medical & Health patients
];

patch(PosStore.prototype, {
    async setup() {
        await super.setup(...arguments);
        // the device's network is back (the POS may have no order to send)
        this._bnOnlineHandler = () => setTimeout(() => this.bnBackOnline(), 2000);
        window.addEventListener("online", this._bnOnlineHandler);
        // Every kept copy is refreshed on the POS setting's interval.
        this._bnKeptTimer = setInterval(() => this.bnRefreshKeptCopies(), this.bnKeptRefreshMs());
        // Browsers slow down or pause timers while the POS tab is hidden or the
        // computer sleeps: away that long, everything is refreshed at once when
        // the POS is back on screen or the computer wakes up - no reload needed.
        this._bnHiddenAt = document.visibilityState === "hidden" ? Date.now() : false;
        this._bnVisibilityHandler = () => {
            if (document.visibilityState === "hidden") {
                this._bnHiddenAt = Date.now();
            } else if (this._bnHiddenAt) {
                const away = Date.now() - this._bnHiddenAt;
                this._bnHiddenAt = false;
                if (away >= this.bnKeptRefreshMs()) {
                    this.bnBackOnline();
                }
            }
        };
        document.addEventListener("visibilitychange", this._bnVisibilityHandler);
        // a minute tick that comes much later than a minute: the computer slept
        this._bnLastTick = Date.now();
        this._bnWakeTimer = setInterval(() => {
            const gap = Date.now() - this._bnLastTick;
            this._bnLastTick = Date.now();
            if (gap >= this.bnKeptRefreshMs()) {
                this.bnBackOnline();
            }
        }, RETRY_MS);
        this._bnResendTimer = setInterval(() => {
            if (this.synch && this.synch.status === "disconnected") {
                this.bnSendPendingOrders();
            }
        }, RETRY_MS);
    },

    /** The interval of the kept copies' refresh (POS setting, in minutes). */
    bnKeptRefreshMs() {
        const minutes = Number(this.config && this.config.bn_kept_refresh_minutes);
        return (minutes >= 1 ? minutes : DEFAULT_REFRESH_MINUTES) * 60 * 1000;
    },

    /** The network is back: send the orders saved offline, refresh the kept copies. */
    async bnBackOnline() {
        await this.bnSendPendingOrders();
        this.bnRefreshKeptCopies();
    },

    async bnSendPendingOrders() {
        if (!this.db.get_orders().length) {
            return;
        }
        try {
            await this.push_orders();
        } catch {
            // still offline, or refused by the server: shown by the sync icon
        }
    },

    set_synch(status, pending) {
        const before = this.synch && this.synch.status;
        super.set_synch(...arguments);
        if (before === "disconnected" && status === "connected") {
            this.bnRefreshKeptCopies();
        }
    },

    /** Stop refreshing one kept copy: this POS has no access to it, or does not use it. */
    bnKeptStop(name) {
        this._bnKeptStopped = this._bnKeptStopped || new Set();
        this._bnKeptStopped.add(name);
    },

    /** Refresh every kept copy now (each one ignores a lost connection). */
    bnRefreshKeptCopies() {
        if (this._bnKeptRefreshing) {
            return;
        }
        this._bnKeptRefreshing = true;
        const calls = KEPT_REFRESHES.filter(
            (name) => typeof this[name] === "function" && !(this._bnKeptStopped && this._bnKeptStopped.has(name))
        ).map((name) =>
            Promise.resolve()
                .then(() => this[name]())
                .catch(() => {})
        );
        Promise.all(calls).finally(() => {
            this._bnKeptRefreshing = false;
        });
    },
});

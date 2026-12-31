/** @odoo-module **/
import { printDashboardElement } from "./print_utils";
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const actionRegistry = registry.category("actions");

class PurchaseDashboard extends Component {
    setup() {
        this.orm = useService("orm");
        this.action = useService("action");

        const today = new Date();
        const start = new Date(today);
        start.setDate(start.getDate() - 29);
        const toDateInput = (date) => {
            const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
            return local.toISOString().slice(0, 10);
        };

        this.state = useState({
            loading: true,
            data: null,
            date_from: toDateInput(start),
            date_to: toDateInput(today),
            states: ["purchase", "done"],
            partner_id: "",
            vendors: [],
            active_tab: "purchase",
        });

        // State filter tabs
        this.stateTabs = [
            { key: "purchase", label: "Purchase Orders", states: ["purchase"] },
            { key: "done", label: "Locked / Done", states: ["done"] },
            { key: "all_done", label: "Received + Done", states: ["purchase", "done"] },
            { key: "rfq", label: "RFQs", states: ["draft", "sent"] },
            { key: "to_approve", label: "To Approve", states: ["to approve"] },
            { key: "all", label: "All", states: ["all"] },
        ];

        onWillStart(async () => {
            await this.load_data();
        });
    }

    _current_filters() {
        const tab = this.stateTabs.find((t) => t.key === this.state.active_tab) ||
            this.stateTabs[0];
        return {
            date_from: this.state.date_from,
            date_to: this.state.date_to,
            states: tab.states,
            partner_id: this.state.partner_id || false,
        };
    }

    /** Ensure an act_window action has both view_mode and views set correctly. */
    _normalizeAction(act) {
        if (!act || act.type !== "ir.actions.act_window") {
            return act;
        }
        const fixed = { ...act };
        // Ensure views is a non-empty array of [id, viewType] tuples
        if (!Array.isArray(fixed.views) || !fixed.views.length) {
            const modes = String(fixed.view_mode || "list,form")
                .split(",")
                .map((v) => v.trim())
                .filter(Boolean);
            fixed.views = modes.map((vt) => [false, vt]);
        }
        // Ensure every entry is a valid [id, type] pair
        fixed.views = fixed.views.map((v) => {
            if (typeof v === "string") return [false, v];
            if (Array.isArray(v) && v.length >= 2) return [v[0] || false, v[1]];
            return [false, "list"];
        });
        // Ensure view_mode matches views
        if (!fixed.view_mode && fixed.views.length) {
            fixed.view_mode = fixed.views.map(([, t]) => t).join(",");
        }
        return fixed;
    }

    /** Helper that normalizes and dispatches the action. */
    async _doWindowAction(ormCall) {
        const act = await ormCall();
        return this.action.doAction(this._normalizeAction(act));
    }

    async load_data() {
        this.state.loading = true;
        try {
            const data = await this.orm.call(
                "bn.purchase.dashboard",
                "get_dashboard_data",
                [this._current_filters()]
            );
            this.state.data = data;
            this.state.vendors = data.vendors || [];
            // Keep input dates in sync with resolved server dates (e.g. shortcuts)
            if (data.date_from && !this._shortcut_applied) {
                this.state.date_from = data.date_from;
                this.state.date_to = data.date_to;
            }
        } catch (e) {
            console.error("Purchase dashboard load failed", e);
        } finally {
            this.state.loading = false;
        }
    }

    async onDateChange(ev) {
        const field = ev.target.name === "start_date" ? "date_from" : "date_to";
        this.state[field] = ev.target.value;
        this._shortcut_applied = false;
        await this.load_data();
    }

    async onQuickDate(ev) {
        const shortcut = ev.target.dataset.value;
        if (shortcut === "last-30-days") {
            const today = new Date();
            const start = new Date(today);
            start.setDate(start.getDate() - 29);
            const toDateInput = (date) => {
                const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
                return local.toISOString().slice(0, 10);
            };
            this.state.date_from = toDateInput(start);
            this.state.date_to = toDateInput(today);
            this._shortcut_applied = false;
            await this.load_data();
            return;
        }
        this._shortcut_applied = true;
        await this.orm.call(
            "bn.purchase.dashboard",
            "get_dashboard_data",
            [{
                ...this._current_filters(),
                shortcut: shortcut,
            }]
        ).then((data) => {
            this.state.data = data;
            this.state.vendors = data.vendors || [];
            this.state.date_from = data.date_from;
            this.state.date_to = data.date_to;
        });
    }

    async onTabChange(tabKey) {
        this.state.active_tab = tabKey;
        await this.load_data();
    }

    async onVendorChange(ev) {
        this.state.partner_id = ev.target.value || "";
        await this.load_data();
    }

    isVendorSelected(vendorId) {
        return String(this.state.partner_id) === String(vendorId);
    }

    async openAllOrders() {
        return this._doWindowAction(() =>
            this.orm.call(
                "bn.purchase.dashboard",
                "open_orders_action",
                [this._current_filters()]
            )
        );
    }

    async openPendingReceipts() {
        return this._doWindowAction(() =>
            this.orm.call(
                "bn.purchase.dashboard",
                "open_pending_receipts_action",
                [this._current_filters()]
            )
        );
    }

    async openRfq() {
        return this._doWindowAction(() =>
            this.orm.call(
                "bn.purchase.dashboard",
                "open_rfq_action",
                [this._current_filters()]
            )
        );
    }

    async openOrderLines() {
        return this._doWindowAction(() =>
            this.orm.call(
                "bn.purchase.dashboard",
                "open_order_lines_action",
                [this._current_filters(), false]
            )
        );
    }

    async openStatusOrders(state) {
        const filters = {
            ...this._current_filters(),
            states: state === "all" ? ["all"] : [state],
        };
        return this._doWindowAction(() =>
            this.orm.call("bn.purchase.dashboard", "open_orders_action", [filters])
        );
    }

    async openVendorOrders(vendorId) {
        const filters = {
            ...this._current_filters(),
            partner_id: vendorId,
        };
        return this._doWindowAction(() =>
            this.orm.call("bn.purchase.dashboard", "open_orders_action", [filters])
        );
    }

    async openProductLines(productId) {
        return this._doWindowAction(() =>
            this.orm.call(
                "bn.purchase.dashboard",
                "open_order_lines_action",
                [this._current_filters(), productId]
            )
        );
    }

    async openNewRfq() {
        return this._doWindowAction(() =>
            this.orm.call("bn.purchase.dashboard", "open_new_rfq_action", [])
        );
    }

    async openStatusHistoryOrder(orderId) {
        return this.openOrder(orderId);
    }

    async openOrder(orderId) {
        return this._doWindowAction(() =>
            this.orm.call("bn.purchase.dashboard", "open_order_form", [orderId])
        );
    }

    stateBadgeClass(state) {
        const map = {
            draft: "bg-secondary",
            sent: "bg-info text-dark",
            "to approve": "bg-warning text-dark",
            purchase: "bg-primary",
            done: "bg-success",
            cancel: "bg-danger",
        };
        return map[state] || "bg-secondary";
    }

    receiptBadgeClass(status) {
        if (status === "full") return "bg-success";
        if (status === "partial") return "bg-warning text-dark";
        if (status === "pending") return "bg-danger";
        return "bg-light text-dark border";
    }
    printDashboard() { printDashboardElement(this.el, "Dashboard Report"); }

}

PurchaseDashboard.template = "bn_dashboard.PurchaseDashboard";
actionRegistry.add("purchase_dashboard", PurchaseDashboard);
/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const actionRegistry = registry.category("actions");

class PurchaseDashboard extends Component {
    setup() {
        this.orm = useService("orm");
        this.action = useService("action");

        const today = new Date();
        const y = today.getFullYear();

        this.state = useState({
            loading: true,
            data: null,
            date_from: `${y}-01-01`,
            date_to: `${y}-12-31`,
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

    async openPendingReceipts() {
        const act = await this.orm.call(
            "bn.purchase.dashboard",
            "open_pending_receipts_action",
            [this._current_filters()]
        );
        return this.action.doAction(act);
    }

    async openRfq() {
        const act = await this.orm.call(
            "bn.purchase.dashboard",
            "open_rfq_action",
            [this._current_filters()]
        );
        return this.action.doAction(act);
    }

    async openOrderLines() {
        const act = await this.orm.call(
            "bn.purchase.dashboard",
            "open_order_lines_action",
            [this._current_filters(), false]
        );
        return this.action.doAction(act);
    }

    async openStatusOrders(state) {
        const filters = {
            ...this._current_filters(),
            states: state === "all" ? ["all"] : [state],
        };
        const act = await this.orm.call(
            "bn.purchase.dashboard",
            "open_orders_action",
            [filters]
        );
        return this.action.doAction(act);
    }

    async openVendorOrders(vendorId) {
        const filters = {
            ...this._current_filters(),
            partner_id: vendorId,
        };
        const act = await this.orm.call(
            "bn.purchase.dashboard",
            "open_orders_action",
            [filters]
        );
        return this.action.doAction(act);
    }

    async openProductLines(productId) {
        const act = await this.orm.call(
            "bn.purchase.dashboard",
            "open_order_lines_action",
            [this._current_filters(), productId]
        );
        return this.action.doAction(act);
    }

    async onDateChange(ev) {
        const field = ev.target.name === "start_date" ? "date_from" : "date_to";
        this.state[field] = ev.target.value;
        this._shortcut_applied = false;
        await this.load_data();
    }

    async onQuickDate(ev) {
        const shortcut = ev.target.dataset.value;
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
        const act = await this.orm.call(
            "bn.purchase.dashboard",
            "open_orders_action",
            [this._current_filters()]
        );
        return this.action.doAction(act);
    }

    async openNewRfq() {
        const act = await this.orm.call(
            "bn.purchase.dashboard",
            "open_new_rfq_action",
            []
        );
        return this.action.doAction(act);
    }

    async openOrder(orderId) {
        const act = await this.orm.call(
            "bn.purchase.dashboard",
            "open_order_form",
            [orderId]
        );
        return this.action.doAction(act);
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
}

PurchaseDashboard.template = "bn_dashboard.PurchaseDashboard";
actionRegistry.add("purchase_dashboard", PurchaseDashboard);
/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const actionRegistry = registry.category("actions");

class BalanceSheetDashboard extends Component {
    setup() {
        this.orm = useService("orm");
        this.action = useService("action");

        const now = new Date();
        this.state = useState({
            data: null,
            filters: null,
            datas: null,
            year: [now.getFullYear()],
            comparison: false,
            comparison_type: null,
            wizard_id: null,
            loading: true,
            comparison_period: 3,
            target_move: "posted",
            date_from: null,
            date_to: null,
        });

        onWillStart(async () => {
            await this.initialize();
        });
    }

    async initialize() {
        try {
            const res = await this.orm.call(
                "bn.balance.sheet.dashboard", "create_wizard", []
            );
            this.state.wizard_id = res.wizard_id;
            await this.load_data();
        } catch (e) {
            console.error("Balance Sheet Dashboard init failed", e);
        }
    }

    async load_data() {
        if (!this.state.wizard_id) {
            return;
        }
        this.state.loading = true;
        try {
            const res = await this.orm.call(
                "bn.balance.sheet.dashboard",
                "get_report_data",
                [
                    this.state.wizard_id,
                    this.state.comparison,
                    this.state.comparison_type,
                ]
            );
            this.state.data = res.data;
            this.state.filters = res.filters;
            this.state.datas = res.datas;
            this.state.wizard_id = res.wizard_id;
        } catch (e) {
            console.error("Failed to load balance sheet data", e);
        } finally {
            this.state.loading = false;
        }
    }

    async apply_filter(vals) {
        if (!this.state.wizard_id) {
            return;
        }
        await this.orm.call(
            "bn.balance.sheet.dashboard",
            "apply_filter",
            [this.state.wizard_id, vals]
        );
        await this.load_data();
    }

    async onDateShortcut(ev) {
        const value = ev.target.dataset.value;
        await this.apply_filter(value);
    }

    async onDateChange(ev) {
        const field = ev.target.name === "start_date" ? "date_from" : "date_to";
        this.state[field] = ev.target.value;
        await this.apply_filter({ [field]: ev.target.value });
    }

    async onTargetChange(ev) {
        this.state.target_move = ev.target.value;
        await this.apply_filter({ target: ev.target.value });
    }

    async toggleJournal(ev) {
        const id = parseInt(ev.target.dataset.id, 10);
        await this.apply_filter({ journal_ids: id });
    }

    async toggleAccount(ev) {
        const id = parseInt(ev.target.dataset.id, 10);
        await this.apply_filter({ account_ids: id });
    }

    async toggleAnalytic(ev) {
        const id = parseInt(ev.target.dataset.id, 10);
        await this.apply_filter({ analytic_ids: id });
    }

    async applyComparisonPeriod() {
        const count = parseInt(this.state.comparison_period, 10) || 1;
        this.state.comparison = count;
        this.state.comparison_type = "month";
        const res = await this.orm.call(
            "bn.balance.sheet.dashboard",
            "get_comparison_months",
            [this.state.wizard_id, count]
        );
        const monthNames = [
            "Jan", "Feb", "Mar", "Apr", "May", "Jun",
            "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
        ];
        const now = new Date();
        this.state.year = [
            monthNames[now.getMonth()] + " " + now.getFullYear(),
        ];
        for (const item of res) {
            const d = new Date(item.date_to);
            this.state.year.push(
                monthNames[d.getMonth()] + " " + d.getFullYear()
            );
        }
        await this.load_data();
    }

    async applyComparisonYear() {
        const count = parseInt(this.state.comparison_period, 10) || 1;
        this.state.comparison = count;
        this.state.comparison_type = "year";
        const res = await this.orm.call(
            "bn.balance.sheet.dashboard",
            "get_comparison_years",
            [this.state.wizard_id, count]
        );
        this.state.year = [new Date().getFullYear()];
        for (const item of res) {
            this.state.year.push(new Date(item.date_to).getFullYear());
        }
        await this.load_data();
    }

    clearComparison() {
        this.state.comparison = false;
        this.state.comparison_type = null;
        this.state.year = [new Date().getFullYear()];
        this.load_data();
    }

    async show_gl() {
        return this.action.doAction({
            type: "ir.actions.client",
            name: "General Ledger",
            tag: "gen_l",
        });
    }
}

BalanceSheetDashboard.template = "bn_dashboard.BalanceSheetDashboard";
actionRegistry.add("balance_sheet_dashboard", BalanceSheetDashboard);
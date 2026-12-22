/** @odoo-module **/
import { printDashboardElement } from "./print_utils";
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
            segments: { provinces: [], cities: [], zones: [] },
            selectedSegmentIds: [],
            segmentPanelOpen: false,
        });

        // Section definitions used by the template (avoids t-call scope issues)
        this.assetSections = [
            { key: "asset_cash", label: "Bank and Cash Accounts" },
            { key: "asset_receivable", label: "Receivables" },
            { key: "asset_current", label: "Current Assets" },
            { key: "asset_prepayments", label: "Prepayments" },
        ];
        this.assetSectionsAfter = [
            { key: "asset_fixed", label: "Fixed Assets" },
            { key: "asset_non_current", label: "Non-current Assets" },
        ];
        this.liabilitySections = [
            { key: "liability_current", label: "Current Liabilities" },
            { key: "liability_payable", label: "Payables" },
        ];
        this.liabilitySectionsAfter = [
            { key: "liability_non_current", label: "Non-current Liabilities" },
        ];
        this.equitySectionsBefore = [
            { key: "equity_unaffected", label: "Current Allocated Earnings" },
        ];
        this.equitySectionsAfter = [
            { key: "equity", label: "Retained Earnings" },
        ];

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
            await Promise.all([this.load_data(), this.loadSegments()]);
        } catch (e) {
            console.error("Balance Sheet Dashboard init failed", e);
        }
    }

    async loadSegments() {
        try {
            this.state.segments = await this.orm.call(
                "bn.balance.sheet.dashboard", "get_segment_tree", []
            );
        } catch (e) {
            console.error("Failed to load balance sheet segments", e);
        }
    }

    toggleSegmentPanel() {
        this.state.segmentPanelOpen = !this.state.segmentPanelOpen;
    }

    /** Segment tab: toggle a Province/City/Zone analytic node in/out of the
     * balance sheet filter, reusing the same analytic_ids contract as
     * toggleAnalytic. */
    async toggleSegment(ev) {
        const id = parseInt(ev.currentTarget.dataset.id, 10);
        const idx = this.state.selectedSegmentIds.indexOf(id);
        if (idx === -1) {
            this.state.selectedSegmentIds.push(id);
        } else {
            this.state.selectedSegmentIds.splice(idx, 1);
        }
        await this.apply_filter({ analytic_ids: id });
    }

    isSegmentSelected(id) {
        return this.state.selectedSegmentIds.includes(id);
    }

    async clearSegments() {
        for (const id of [...this.state.selectedSegmentIds]) {
            await this.apply_filter({ analytic_ids: id });
        }
        this.state.selectedSegmentIds = [];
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

    // ---- template helpers -------------------------------------------------

    /** Numeric value of an amount string like "1,234.56" or "-0.00". */
    _num(val) {
        if (!val) {
            return 0;
        }
        return parseFloat(String(val).replace(/,/g, "")) || 0;
    }

    /** Return accounts for a section that are non-zero in at least one period. */
    getAccounts(section) {
        if (!this.state.datas || !this.state.datas.length) {
            return [];
        }
        const first = this.state.datas[0];
        if (!first || !first[section] || !Array.isArray(first[section])) {
            return [];
        }
        const list = first[section][0] || [];
        return list.filter((acc) =>
            this.state.datas.some(
                (d) => this._num(this.getAmount(d, section, acc.name)) !== 0
            )
        );
    }

    /** Return the amount string for an account name in a given period. */
    getAmount(d, section, accountName) {
        if (!d || !d[section] || !Array.isArray(d[section])) {
            return "0.00";
        }
        const list = d[section][0] || [];
        const found = list.find((a) => a.name === accountName);
        return found ? found.amount : "0.00";
    }

    /** Return the formatted section total for a given period. */
    getSectionTotal(d, section) {
        if (!d || !d[section] || !Array.isArray(d[section])) {
            return "0.00";
        }
        return d[section][1] || "0.00";
    }

    async show_gl() {
        return this.action.doAction({
            type: "ir.actions.client",
            name: "General Ledger",
            tag: "gen_l",
        });
    }
    printDashboard() { printDashboardElement(this.el, "Dashboard Report"); }

}

BalanceSheetDashboard.template = "bn_dashboard.BalanceSheetDashboard";
actionRegistry.add("balance_sheet_dashboard", BalanceSheetDashboard);
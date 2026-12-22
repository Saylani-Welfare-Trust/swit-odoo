/** @odoo-module **/
import { printDashboardElement } from "./print_utils";
import { registry } from "@web/core/registry";
import { loadBundle } from "@web/core/assets";
import { browser } from "@web/core/browser/browser"; 
import { Component, onWillStart, onMounted, useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";

const FILTER_STORAGE_KEY = 'profile_management_dashboard_filters';

export class ProfileManagementDashboard extends Component {
    setup() {
        this.orm = useService('orm');
        this.actionService = useService("action");

        let savedFilters = {};
        const rawFilters = browser.sessionStorage.getItem(FILTER_STORAGE_KEY);
        if (rawFilters) {
            try { savedFilters = JSON.parse(rawFilters); } catch (e) {}
        }

        this.state = useState({
            date_from: savedFilters.date_from || '',
            date_to: savedFilters.date_to || '',
            comparison_mode: savedFilters.comparison_mode || 'month',
            comparison_period1: savedFilters.comparison_period1 || '',
            comparison_period2: savedFilters.comparison_period2 || '',
            comparison_result: { p1: {}, p2: {}, diffs: {} },
            
            kpi: { registered: 0, draft: 0, rejected: 0, donors: 0, donees: 0, individuals: 0 },
            chart_regs: { labels: [], data: [] },
            chart_cats: { labels: [], data: [] },
            
            // Donors
            pos_top_donors: [],
            box_top_donors: [],
            home_top_donors: [],
            import_top_donors: [],
            online_top_donors: [],
            in_kind_top_donors: [],
            
            // Donees
            welfare_top_donees: [],
            microfinance_top_donees: [],
            medical_top_donees: [],
        });

        this._charts = {};
        this.is_mounted = false;

        onWillStart(async () => {
            // Chart.js of Odoo, loaded only when a dashboard opens
            await loadBundle("web.chartjs_lib");
            this._init_comparison_periods();
            await Promise.all([this.fetch_data(), this.fetch_comparison()]);
        });
        onMounted(() => {
            this.is_mounted = true;
            this.render_charts();
        });
    }

    save_filters() {
        browser.sessionStorage.setItem(FILTER_STORAGE_KEY, JSON.stringify({
            date_from: this.state.date_from,
            date_to: this.state.date_to,
            comparison_mode: this.state.comparison_mode,
            comparison_period1: this.state.comparison_period1,
            comparison_period2: this.state.comparison_period2,
        }));
    }

    async fetch_data() {
        try {
            const data = await this.orm.call('profile.management.dashboard', 'get_dashboard_data', [
                this.state.date_from || null,
                this.state.date_to || null,
            ]);
            
            this.state.kpi = data.kpi;
            this.state.chart_regs = data.chart_regs;
            this.state.chart_cats = data.chart_cats;
            
            this.state.pos_top_donors = data.pos_top_donors;
            this.state.box_top_donors = data.box_top_donors;
            this.state.home_top_donors = data.home_top_donors;
            this.state.import_top_donors = data.import_top_donors;
            this.state.online_top_donors = data.online_top_donors;
            this.state.in_kind_top_donors = data.in_kind_top_donors;

            this.state.welfare_top_donees = data.welfare_top_donees;
            this.state.microfinance_top_donees = data.microfinance_top_donees;
            this.state.medical_top_donees = data.medical_top_donees;
        } catch (error) {
            console.error("Dashboard Fetch Error:", error);
            this.env.services.notification.add("Failed to load dashboard data.", { type: "danger" });
        }
        if (this.is_mounted) this.render_charts();
    }

    async applyFilter() {
        this.save_filters();
        await Promise.all([this.fetch_data(), this.fetch_comparison()]);
    }

    _init_comparison_periods() {
        const today = new Date();
        if (this.state.comparison_mode === 'year') {
            if (!this.state.comparison_period1) {
                this.state.comparison_period1 = String(today.getFullYear() - 1);
            }
            if (!this.state.comparison_period2) {
                this.state.comparison_period2 = String(today.getFullYear());
            }
        } else {
            const fmt_m = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
            if (!this.state.comparison_period1) {
                this.state.comparison_period1 = fmt_m(new Date(today.getFullYear(), today.getMonth() - 1, 1));
            }
            if (!this.state.comparison_period2) {
                this.state.comparison_period2 = fmt_m(today);
            }
        }
    }

    async onchange_comparison_mode() {
        this.state.comparison_period1 = '';
        this.state.comparison_period2 = '';
        this._init_comparison_periods();
        await this.fetch_comparison();
    }

    async fetch_comparison() {
        try {
            const data = await this.orm.call(
                'profile.management.dashboard',
                'get_comparison_data',
                [this.state.comparison_mode,
                 this.state.comparison_period1,
                 this.state.comparison_period2]
            );
            this.state.comparison_result = data;
        } catch (error) {
            console.error("Comparison Fetch Error:", error);
        }
    }

    clearFilter() {
        this.state.date_from = '';
        this.state.date_to = '';
        browser.sessionStorage.removeItem(FILTER_STORAGE_KEY);
        this.applyFilter();
    }

    setQuickDate(type) {
        const today = new Date();
        const yyyy = today.getFullYear();
        const month = today.getMonth();
        const fmt = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

        if (type === 'this_month') {
            this.state.date_from = fmt(new Date(yyyy, month, 1));
            this.state.date_to = fmt(new Date(yyyy, month + 1, 0));
        } else if (type === 'last_month') {
            this.state.date_from = fmt(new Date(yyyy, month - 1, 1));
            this.state.date_to = fmt(new Date(yyyy, month, 0));
        } else if (type === 'this_year') {
            this.state.date_from = `${yyyy}-01-01`;
            this.state.date_to = `${yyyy}-12-31`;
        }
        this.applyFilter();
    }

    render_charts() {
        const ctx1 = $("#pm_chart_regs");
        if (ctx1.length) {
            if (this._charts.regs) this._charts.regs.destroy();
            this._charts.regs = new Chart(ctx1, {
                type: 'bar',
                data: { labels: this.state.chart_regs.labels, datasets: [{ label: 'Registrations', data: this.state.chart_regs.data, backgroundColor: "rgba(75, 192, 192, 0.8)" }] },
                options: { responsive: true, maintainAspectRatio: false }
            });
        }
        const ctx2 = $("#pm_chart_cats");
        if (ctx2.length) {
            if (this._charts.cats) this._charts.cats.destroy();
            this._charts.cats = new Chart(ctx2, {
                type: 'doughnut',
                data: { labels: this.state.chart_cats.labels, datasets: [{ data: this.state.chart_cats.data, backgroundColor: ["#4bc0c0", "#36a2eb", "#ff6384", "#ffce56", "#cc65fe", "#ff9f40"] }] },
                options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { position: 'right' } } }
            });
        }
    }

    formatStateName(s) { return s ? s.charAt(0).toUpperCase() + s.slice(1).replace(/_/g, ' ') : ''; }
    getStateColor(s) {
        if (!s) return 'bg-secondary';
        s = s.toLowerCase();
        if (['register', 'available', 'paid', 'done'].includes(s)) return 'bg-success';
        if (['draft', 'pending'].includes(s)) return 'bg-warning text-dark';
        if (['reject', 'rejected', 'cancel'].includes(s)) return 'bg-danger';
        return 'bg-info text-white';
    }
    // ------------------------------------------------------------------
    // Build the domain that mirrors the dashboard's current filters
    // ------------------------------------------------------------------
    getFilterDomain(model) {
        const domain = [];
        if (!this.state.date_from && !this.state.date_to) return domain;

        // Date field per model — matches what the backend uses for each
        const DATE_FIELD = {
            'res.partner': 'create_date',
            'pos.order': 'date_order',
            'rider.collection': 'date',
            'donation.home.service': 'create_date',
            'donation': 'create_date',                 // adjust if your model uses 'date'
            'api.donation': 'created_at',
            'donation.in.kind': 'create_date',
            'welfare.line': 'collection_date',
            'welfare.recurring.line': 'collection_date',
            'medical.equipment': 'create_date',
            'microfinance.application': 'create_date', // adjust per your model
            'microfinance.loan': 'create_date',
            'microfinance.request': 'create_date',
        }[model] || 'create_date';

        // Match the backend: date fields on res.partner are Datetime → add time bounds
        const isDatetime = ['res.partner', 'donation.home.service', 'donation.in.kind',
                            'api.donation', 'medical.equipment',
                            'microfinance.application', 'microfinance.loan',
                            'microfinance.request'].includes(model);

        if (this.state.date_from) {
            const v = isDatetime ? `${this.state.date_from} 00:00:00` : this.state.date_from;
            domain.push([DATE_FIELD, '>=', v]);
        }
        if (this.state.date_to) {
            const v = isDatetime ? `${this.state.date_to} 23:59:59` : this.state.date_to;
            domain.push([DATE_FIELD, '<=', v]);
        }
        return domain;
    }

    // ------------------------------------------------------------------
    // Open a list view with the dashboard date filters automatically applied
    // ------------------------------------------------------------------
    openView(model, domain = []) {
        const fullDomain = [...domain, ...this.getFilterDomain(model)];
        this.actionService.doAction({
            type: 'ir.actions.act_window',
            res_model: model,
            views: [[false, 'list'], [false, 'form']],
            domain: fullDomain,
            target: 'current',
        });
    }
    printDashboard() { printDashboardElement(this.el, "Dashboard Report"); }

}

ProfileManagementDashboard.template = 'ProfileManagementDashboard';
registry.category("actions").add("profile_management_dashboard", ProfileManagementDashboard);
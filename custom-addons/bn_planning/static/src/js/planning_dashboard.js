/** @odoo-module **/
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { browser } from "@web/core/browser/browser";
import { loadBundle, loadJS } from "@web/core/assets";
import { Component, onWillStart, useEffect, useRef, useState } from "@odoo/owl";

const STORAGE_KEY = "bn_planning_dashboard_filters";
const FILTER_KEYS = ["date_from", "date_to", "active_preset", "program_id", "province_id", "city_id",
    "branch_id", "plan_kind"];

function iso(d) {
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${d.getFullYear()}-${m}-${day}`;
}

/** Planning Dashboard: plans by step, program lines due, cash forecast,
 *  charts and the latest plans, in the look of the bn_dashboard screens. */
export class PlanningDashboard extends Component {
    static template = "bn_planning.PlanningDashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.programRef = useRef("programChart");
        this.stateRef = useRef("stateChart");
        this.transferRef = useRef("transferChart");
        this.cashRef = useRef("cashChart");
        this.charts = {};

        const today = new Date();
        let saved = {};
        try {
            saved = JSON.parse(browser.sessionStorage.getItem(STORAGE_KEY) || "{}");
        } catch {
            saved = {};
        }
        this.state = useState({
            loading: true,
            data: null,
            options: { programs: [], provinces: [], cities: [], branches: [] },
            date_from: iso(new Date(today.getFullYear(), today.getMonth(), 1)),
            date_to: iso(new Date(today.getFullYear(), today.getMonth() + 1, 0)),
            active_preset: "this_month",
            program_id: "",
            province_id: "",
            city_id: "",
            branch_id: "",
            plan_kind: "",
            ...saved,
        });

        onWillStart(async () => {
            await this.loadChartLib();
            this.state.options = await this.orm.call("planning.dashboard", "get_filter_options", []);
            await this.loadData();
        });

        useEffect(() => {
            if (this.state.loading || !this.state.data) {
                this.destroyCharts();
                return;
            }
            this.renderCharts();
            return () => this.destroyCharts();
        });
    }

    async loadChartLib() {
        try {
            await loadBundle("web.chartjs_lib");
        } catch {
            await loadJS("/web/static/lib/Chart/Chart.js");
        }
    }

    get filters() {
        const filters = {};
        for (const key of FILTER_KEYS) {
            filters[key] = this.state[key];
        }
        return filters;
    }

    saveFilters() {
        browser.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(this.filters));
    }

    async loadData() {
        this.state.loading = true;
        this.saveFilters();
        try {
            this.state.data = await this.orm.call("planning.dashboard", "get_dashboard_data", [this.filters]);
        } finally {
            this.state.loading = false;
        }
    }

    // ── filters ──────────────────────────────────────────────────────────
    get cities() {
        const province = parseInt(this.state.province_id, 10);
        return province ? this.state.options.cities.filter((c) => c.province_id === province)
            : this.state.options.cities;
    }

    get branches() {
        const city = parseInt(this.state.city_id, 10);
        if (city) {
            return this.state.options.branches.filter((b) => b.city_id === city);
        }
        const province = parseInt(this.state.province_id, 10);
        if (province) {
            const cityIds = new Set(this.cities.map((c) => c.id));
            return this.state.options.branches.filter((b) => cityIds.has(b.city_id));
        }
        return this.state.options.branches;
    }

    applyPreset(ev) {
        const preset = ev.currentTarget.dataset.preset;
        const today = new Date();
        let from = null;
        let to = null;
        if (preset === "this_month") {
            from = new Date(today.getFullYear(), today.getMonth(), 1);
            to = new Date(today.getFullYear(), today.getMonth() + 1, 0);
        } else if (preset === "next_month") {
            from = new Date(today.getFullYear(), today.getMonth() + 1, 1);
            to = new Date(today.getFullYear(), today.getMonth() + 2, 0);
        } else if (preset === "last_month") {
            from = new Date(today.getFullYear(), today.getMonth() - 1, 1);
            to = new Date(today.getFullYear(), today.getMonth(), 0);
        } else if (preset === "this_quarter") {
            const q = Math.floor(today.getMonth() / 3) * 3;
            from = new Date(today.getFullYear(), q, 1);
            to = new Date(today.getFullYear(), q + 3, 0);
        } else if (preset === "ytd") {
            from = new Date(today.getFullYear(), 0, 1);
            to = today;
        }
        this.state.date_from = from ? iso(from) : "";
        this.state.date_to = to ? iso(to) : "";
        this.state.active_preset = preset;
        this.loadData();
    }

    onDateChange() {
        this.state.active_preset = "";
        this.loadData();
    }

    onProvinceChange() {
        this.state.city_id = "";
        this.state.branch_id = "";
        this.loadData();
    }

    onCityChange() {
        this.state.branch_id = "";
        this.loadData();
    }

    resetFilters() {
        const today = new Date();
        Object.assign(this.state, {
            date_from: iso(new Date(today.getFullYear(), today.getMonth(), 1)),
            date_to: iso(new Date(today.getFullYear(), today.getMonth() + 1, 0)),
            active_preset: "this_month", program_id: "", province_id: "", city_id: "", branch_id: "",
            plan_kind: "",
        });
        this.loadData();
    }

    refresh() {
        this.loadData();
    }

    print() {
        window.print();
    }

    // ── drill-down ───────────────────────────────────────────────────────
    openCard(card) {
        const isPlan = card.model === "monthly.planning";
        this.action.doAction({
            type: "ir.actions.act_window",
            name: card.label,
            res_model: card.model,
            domain: card.domain,
            views: isPlan ? [[false, "list"], [false, "form"]] : [[false, "list"], [false, "pivot"], [false, "form"]],
            context: { create: false },
            target: "current",
        });
    }

    openPlan(planId) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "monthly.planning",
            res_id: planId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openPlans(row) {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: row.name,
            res_model: "monthly.planning",
            domain: [["id", "in", row.plan_ids]],
            views: [[false, "list"], [false, "form"]],
            context: { create: false },
            target: "current",
        });
    }

    // ── formatting ───────────────────────────────────────────────────────
    money(value) {
        const currency = (this.state.data && this.state.data.currency) || { symbol: "", position: "before" };
        const text = Math.round(value || 0).toLocaleString();
        return currency.position === "after" ? `${text} ${currency.symbol}` : `${currency.symbol} ${text}`;
    }

    number(value) {
        return Math.round(value || 0).toLocaleString();
    }

    // ── charts ───────────────────────────────────────────────────────────
    destroyCharts() {
        for (const chart of Object.values(this.charts)) {
            chart.destroy();
        }
        this.charts = {};
    }

    renderCharts() {
        this.destroyCharts();
        if (typeof Chart === "undefined") {
            return;
        }
        const data = this.state.data;
        const money = (value) => this.money(value);
        const moneyAxis = { y: { beginAtZero: true, ticks: { callback: (v) => money(v) } } };
        const moneyTooltip = {
            tooltip: { callbacks: { label: (ctx) => `${ctx.dataset.label}: ${money(ctx.parsed.y)}` } },
        };
        if (this.programRef.el) {
            this.charts.program = new Chart(this.programRef.el, {
                type: "bar",
                data: {
                    labels: data.by_program.labels,
                    datasets: [
                        { label: "Requested", data: data.by_program.requested, backgroundColor: "#adb5bd" },
                        { label: "Approved", data: data.by_program.approved, backgroundColor: "#0d6efd" },
                        { label: "Transferred", data: data.by_program.transferred, backgroundColor: "#198754" },
                    ],
                },
                options: { responsive: true, maintainAspectRatio: false, scales: moneyAxis, plugins: moneyTooltip },
            });
        }
        if (this.stateRef.el) {
            this.charts.state = new Chart(this.stateRef.el, {
                type: "doughnut",
                data: {
                    labels: data.by_state.map((s) => s.label),
                    datasets: [{
                        data: data.by_state.map((s) => s.count),
                        backgroundColor: data.by_state.map((s) => s.color),
                    }],
                },
                options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { position: "bottom" } } },
            });
        }
        if (this.transferRef.el) {
            this.charts.transfer = new Chart(this.transferRef.el, {
                type: "line",
                data: {
                    labels: data.transfers.labels,
                    datasets: [{
                        label: "Transferred (at cost)", data: data.transfers.values, borderColor: "#198754",
                        backgroundColor: "rgba(25, 135, 84, 0.15)", fill: true, tension: 0.3,
                    }],
                },
                options: { responsive: true, maintainAspectRatio: false, scales: moneyAxis, plugins: moneyTooltip },
            });
        }
        if (this.cashRef.el) {
            this.charts.cash = new Chart(this.cashRef.el, {
                type: "bar",
                data: {
                    labels: data.cash.labels,
                    datasets: [
                        { label: "Cash In", data: data.cash.cash_in, backgroundColor: "#198754" },
                        { label: "Cash Out", data: data.cash.cash_out, backgroundColor: "#dc3545" },
                    ],
                },
                options: { responsive: true, maintainAspectRatio: false, scales: moneyAxis, plugins: moneyTooltip },
            });
        }
    }
}

registry.category("actions").add("bn_planning_dashboard", PlanningDashboard);

/** @odoo-module **/
import { printDashboardElement } from "./print_utils";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Component, onWillStart, useRef, useState, useEffect } from "@odoo/owl";
import { loadJS, loadBundle } from "@web/core/assets";

export class ShariahDashboard extends Component {
    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");

        this.segmentRef = useRef("segmentChart");
        this.flowRef = useRef("segmentFlowChart");
        this.planName = this.constructor.planName || "Segment";

        const today = new Date();
        this.state = useState({
            data: null,
            loading: true,
            date_from: this._iso(new Date(today.getFullYear(), 0, 1)),
            date_to: this._iso(today),
            active_preset: "ytd",
            analytic_id: false,
            segments: [],
            selected_id: false,
            path: [],
            drawerOpen: false,
            drawerLoading: false,
            drawerNode: null,
            drawerData: null,
        });

        // Bind OWL template callbacks as instance arrow functions. In this
        // dashboard's Odoo asset/compiler context, prototype-method callbacks
        // can be invoked without the component as `this`.
        this.openNode = (ev) => this._openNode(ev);
        this.goToLevel = (ev) => this._goToLevel(ev);
        this.openDrawerChild = (ev) => this._openDrawerChild(ev);
        this.closeDrawer = () => this._closeDrawer();

        this.charts = {};

        onWillStart(async () => {
            await this._loadChartJs();
            await this.fetch_dropdowns();
            await this.loadData();
        });

        useEffect(() => {
            if (this.state.loading || !this.state.data) {
                this._destroyCharts();
                return;
            }
            this.renderCharts();
            return () => this._destroyCharts();
        });
    }

    get dashboardTitle() {
        return this.planName === "Segment"
            ? "Shariah Law Fund Management"
            : "Shariah Location Fund Management";
    }

    _iso(d) {
        const y = d.getFullYear();
        const m = String(d.getMonth() + 1).padStart(2, "0");
        const day = String(d.getDate()).padStart(2, "0");
        return `${y}-${m}-${day}`;
    }

    async _loadChartJs() {
        try {
            await loadBundle("web.chartjs_lib");
        } catch (e) {
            await loadJS("/web/static/lib/Chart/Chart.js");
        }
    }

    async fetch_dropdowns() {
        try {
            // the segments with Shariah figures that the user may see
            const segments = await this.orm.call("shariah.dashboard", "get_segments", [this.planName]);
            this.state.segments = segments;
        } catch (err) {
            console.error("Failed to load segments:", err);
        }
    }

    async loadData() {
        this.state.loading = true;
        try {
            this.state.data = await this.orm.call(
                "shariah.dashboard",
                "get_dashboard_data",
                [
                    this.state.date_from || false, 
                    this.state.date_to || false, 
                    this.state.selected_id || false,
                    this.planName
                ]
            );
        } catch (err) {
            console.error("[Shariah Dashboard] failed:", err);
            this.state.data = null;
        } finally {
            this.state.loading = false;
        }
    }

    async applyFilter(ev) {
        if (ev.target.name === "date_from") this.state.date_from = ev.target.value;
        else if (ev.target.name === "date_to") this.state.date_to = ev.target.value;
        
        this.state.active_preset = null;
        await this.loadData();
        if (this.state.drawerOpen && this.state.drawerNode) {
            await this._loadDrawerNode(this.state.drawerNode);
        }
    }

    async applyPreset(ev) {
        const preset = ev.currentTarget.dataset.preset;
        const t = new Date();
        let from, to;
        switch (preset) {
            case "this_month":
                from = new Date(t.getFullYear(), t.getMonth(), 1);
                to = t; break;
            case "last_month":
                from = new Date(t.getFullYear(), t.getMonth() - 1, 1);
                to = new Date(t.getFullYear(), t.getMonth(), 0); break;
            case "this_quarter": {
                const q = Math.floor(t.getMonth() / 3);
                from = new Date(t.getFullYear(), q * 3, 1);
                to = t; break;
            }
            case "ytd":
                from = new Date(t.getFullYear(), 0, 1);
                to = t; break;
            case "all_time":
                from = null; to = null; break;
            default:
                return;
        }
        this.state.date_from = from ? this._iso(from) : "";
        this.state.date_to = to ? this._iso(to) : "";
        this.state.active_preset = preset;
        await this.loadData();
        if (this.state.drawerOpen && this.state.drawerNode) {
            await this._loadDrawerNode(this.state.drawerNode);
        }
    }


    // Open a hierarchy node in a right-side drawer without leaving the dashboard.
    async _openNode(ev) {
        const rawId = ev?.currentTarget?.dataset?.nodeId;
        const nodeId = Number(rawId);
        if (!Number.isInteger(nodeId) || nodeId <= 0) {
            console.warn("Shariah dashboard: clicked row has no valid analytic node id.");
            return;
        }
        const node = (this.state.data?.segments || []).find((item) => item.id === nodeId)
            || this.state.segments.find((item) => item.id === nodeId);
        if (!node) {
            console.warn("Shariah dashboard: analytic node not found", nodeId);
            return;
        }
        await this._loadDrawerNode(node);
    }

    async _loadDrawerNode(node) {
        this.state.drawerOpen = true;
        this.state.drawerLoading = true;
        this.state.drawerNode = node;
        this.state.drawerData = null;
        try {
            this.state.drawerData = await this.orm.call(
                "shariah.dashboard",
                "get_dashboard_data",
                [this.state.date_from || false, this.state.date_to || false, node.id, this.planName]
            );
            const root = (this.state.drawerData.segments || []).find((item) => item.id === node.id);
            if (root) this.state.drawerNode = root;
        } catch (err) {
            console.error("[Shariah Dashboard] failed to load drawer:", err);
            this.state.drawerData = null;
        } finally {
            this.state.drawerLoading = false;
        }
    }

    async _openDrawerChild(ev) {
        const nodeId = Number(ev?.currentTarget?.dataset?.nodeId);
        if (!Number.isInteger(nodeId) || nodeId <= 0) return;
        const node = (this.state.drawerData?.segments || []).find((item) => item.id === nodeId);
        if (node) await this._loadDrawerNode(node);
    }

    _closeDrawer() {
        this.state.drawerOpen = false;
        this.state.drawerNode = null;
        this.state.drawerData = null;
        this.state.drawerLoading = false;
    }

    get drawerChildren() {
        const id = this.state.drawerNode?.id;
        return (this.state.drawerData?.segments || []).filter((node) => node.parent_id === id);
    }

    // Handle breadcrumb clicks through the DOM event. Avoid inline arrow
    // expressions in the QWeb template, which can lose the component context
    // and leave `this` undefined when accessing this.state.
    _goToLevel(ev) {
        const rawLevel = ev?.currentTarget?.dataset?.level;
        const level = Number(rawLevel);
        if (!Number.isInteger(level) || level < -1) {
            console.warn("Shariah dashboard: invalid breadcrumb level", rawLevel);
            return;
        }
        const safeLevel = Math.min(level, this.state.path.length - 1);
        this.state.path = this.state.path.slice(0, safeLevel + 1);
        this.state.selected_id = this.state.path.length
            ? this.state.path[this.state.path.length - 1].id : false;
        return this.loadData();
    }

    get currentNodes() {
        const parentId = this.state.selected_id || false;
        return (this.state.data?.segments || []).filter(
            (node) => (node.parent_id || false) === parentId
        );
    }

    get rootNodes() {
        return (this.state.data?.segments || []).filter((node) => !node.parent_id);
    }

    refresh() { return this.loadData(); }
    print() { printDashboardElement(this.el, "Dashboard Report"); }

    get visibleSegments() {
        return this.currentNodes;
    }

    formatCurrency(v) {
        if (v === undefined || v === null) return "0.00";
        return new Intl.NumberFormat("en-US", {
            minimumFractionDigits: 2, maximumFractionDigits: 2,
        }).format(v);
    }

    _destroyCharts() {
        Object.values(this.charts).forEach((c) => { try { c && c.destroy(); } catch (e) {} });
        this.charts = {};
    }

    renderCharts() {
        this._destroyCharts();
        const d = this.state.data;
        if (!d) return;

        // Main-plan chart: top-level Segment or Location balances (e.g. Nafia/Wajiba).
        if (this.segmentRef.el) {
            const roots = this.currentNodes;
            this.charts.segment = new Chart(this.segmentRef.el, {
                type: "bar",
                data: {
                    labels: roots.map((x) => x.name),
                    datasets: [{
                        label: "Closing Balance",
                        data: roots.map((x) => x.closing_balance),
                        backgroundColor: "#4776a8",
                        borderRadius: 4,
                    }],
                },
                options: {
                    responsive: true, maintainAspectRatio: false,
                    plugins: { legend: { display: false } },
                    scales: { y: { beginAtZero: false, title: { display: true, text: "Amount (Rs)" } } },
                },
            });
        }
        // Segment/location-based movement: compare inflow and outflow per
        // visible analytic node instead of category-only doughnut charts.
        if (this.flowRef.el) {
            const nodes = this.currentNodes;
            this.charts.flow = new Chart(this.flowRef.el, {
                type: "bar",
                data: {
                    labels: nodes.map((x) => x.name),
                    datasets: [
                        { label: "Inflows", data: nodes.map((x) => x.inflow), backgroundColor: "#28a745", borderRadius: 4 },
                        { label: "Outflows", data: nodes.map((x) => x.outflow), backgroundColor: "#dc3545", borderRadius: 4 },
                    ],
                },
                options: {
                    responsive: true, maintainAspectRatio: false,
                    interaction: { mode: "index", intersect: false },
                    plugins: { legend: { position: "top" } },
                    scales: {
                        x: { grid: { display: false } },
                        y: { beginAtZero: true, title: { display: true, text: "Amount (Rs)" } },
                    },
                },
            });
        }
    }
    printDashboard() { printDashboardElement(this.el, "Dashboard Report"); }

}

ShariahDashboard.template = "bn_dashboard.ShariahDashboardTemplate";

export class ShariahSegmentDashboard extends ShariahDashboard {}
ShariahSegmentDashboard.planName = "Segment";
ShariahSegmentDashboard.template = "bn_dashboard.ShariahDashboardTemplate";

export class ShariahLocationDashboard extends ShariahDashboard {}
ShariahLocationDashboard.planName = "Location";
ShariahLocationDashboard.template = "bn_dashboard.ShariahDashboardTemplate";

registry.category("actions").add("shariah_dashboard", ShariahSegmentDashboard);
registry.category("actions").add("shariah_location_dashboard", ShariahLocationDashboard);
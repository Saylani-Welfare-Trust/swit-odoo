/** @odoo-module **/
import { printDashboardElement } from "./print_utils";
import { registry } from "@web/core/registry";
import { loadBundle } from "@web/core/assets";
import { _t } from "@web/core/l10n/translation";
import { Component, onWillStart, onMounted, useState, onWillDestroy } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";

export class PosDashboard extends Component {
    setup() {
        super.setup(...arguments);
        this.orm = useService('orm');
        this.user = useService("user");
        this.actionService = useService("action");

        this.is_mounted = false;

        this.state = useState({
            config_id: null,
            shops: [],
            province_id: null,
            city_id: null,
            zone_id: null,
            segment_l1: null,
            segment_l2: null,
            segment_l3: null,
            segment_l4: null,
            segment_type: '',
            provinces: [],
            cities: [],
            zones: [],
            segments_l1: [],
            segments_l2: [],
            segments_l3: [],
            segments_l4: [],
            category_id: null,
            categories: [],
            amount_min: null,
            products_by_category: { cities: [], groups: [], totals: {}, grand_total: '' },
            comparison_mode: 'month',
            comparison_period1: '',
            comparison_period2: '',
            comparison_result: { p1: {}, p2: {}, diffs: {} },
            category_time_series: { columns: [], groups: [], 
                                    grand_totals: {}, grand_total: '' },
            amount_max: null,
            date_from: '',
            date_to: '',
            sales_period: 'pos_hourly_sales',
            payment_details: [],
            top_salesperson: [],
            selling_product: [],
            top_products_amount: [],
            total_sale: [],
            total_order_count: [],
            total_refund_count: [],
            total_session: [],
            today_refund_total: [],
            today_sale: [],
            cheque_count: 0,
            deposit_count: 0,
            transfer_count: 0,
        });

        // Restore filter state from sessionStorage if it exists
        const savedStateStr = sessionStorage.getItem('pos_dashboard_filter_state');
        if (savedStateStr) {
            try {
                const saved = JSON.parse(savedStateStr);
                // Default comparison periods if not saved
                if (!this.state.comparison_period1 || !this.state.comparison_period2) {
                    this._init_comparison_periods();
                }

                for (const key in saved) {
                    if (this.state[key] !== undefined) {
                        this.state[key] = saved[key];
                    }
                }
            } catch (e) {
                console.warn("Failed to parse saved dashboard state", e);
            }
        }

        this._charts = {};

        onWillStart(async () => {
            // Chart.js of Odoo, loaded only when a dashboard opens
            await loadBundle("web.chartjs_lib");
            this._init_comparison_periods();
            await Promise.all([this.fetch_dropdowns(), this.fetch_data(), this.fetch_comparison()]);
        });

        onMounted(async () => {
            this.is_mounted = true;
            await this.render_all_charts();
            
            // Restore scroll position
            const savedScroll = sessionStorage.getItem('pos_dashboard_scroll');
            if (savedScroll) {
                // Odoo's main scrollable container is usually .o_content
                const scrollable = document.querySelector('.o_content');
                if (scrollable) {
                    scrollable.scrollTop = parseInt(savedScroll, 10);
                } else {
                    window.scrollTo(0, parseInt(savedScroll, 10));
                }
            }
        });

        onWillDestroy(() => {
            // Save filter state
                const stateToSave = {
                config_id: this.state.config_id,
                province_id: this.state.province_id,
                city_id: this.state.city_id,
                zone_id: this.state.zone_id,
                segment_l1: this.state.segment_l1,
                segment_l2: this.state.segment_l2,
                segment_l3: this.state.segment_l3,
                segment_l4: this.state.segment_l4,
                segment_type: this.state.segment_type,
                category_id: this.state.category_id,
                amount_min: this.state.amount_min,
                amount_max: this.state.amount_max,
                date_from: this.state.date_from,
                date_to: this.state.date_to,
                sales_period: this.state.sales_period,
                // Comparison
                comparison_mode: this.state.comparison_mode,
                comparison_period1: this.state.comparison_period1,
                comparison_period2: this.state.comparison_period2,
            };
            sessionStorage.setItem('pos_dashboard_filter_state', JSON.stringify(stateToSave));

            // Save scroll position
            const scrollable = document.querySelector('.o_content');
            const scrollTop = scrollable ? scrollable.scrollTop : window.scrollY;
            sessionStorage.setItem('pos_dashboard_scroll', scrollTop);
        });
    }

    async fetch_dropdowns() {
        const [shops, hierarchy, categories] = await Promise.all([
            this.orm.call('pos.order', 'get_shops', []),
            this.orm.call('pos.order', 'get_location_hierarchy', []),
            this.orm.call('pos.order', 'get_pos_categories', []),
        ]);
        this.state.shops = shops;
        
        this.state.provinces = hierarchy.provinces || [];
        this.state.cities = hierarchy.cities || [];
        this.state.zones = hierarchy.zones || [];
        this.state.segments_l1 = hierarchy.segments_l1 || [];
        this.state.segments_l2 = hierarchy.segments_l2 || [];
        this.state.segments_l3 = hierarchy.segments_l3 || [];
        this.state.segments_l4 = hierarchy.segments_l4 || [];

        this.state.categories = categories;
    }

    get filteredCities() {
        if (!this.state.province_id) return this.state.cities;
        const pId = parseInt(this.state.province_id, 10);
        return this.state.cities.filter(c => c.province_id === pId);
    }

    get filteredZones() {
        if (!this.state.city_id) return this.state.zones;
        const cId = parseInt(this.state.city_id, 10);
        return this.state.zones.filter(z => z.city_id === cId);
    }

    get filteredShops() {
        let shops = this.state.shops;
        if (this.state.province_id) {
            const pId = parseInt(this.state.province_id, 10);
            shops = shops.filter(s => s.province_id === pId);
        }
        if (this.state.city_id) {
            const cId = parseInt(this.state.city_id, 10);
            shops = shops.filter(s => s.city_id === cId);
        }
        if (this.state.zone_id) {
            const zId = parseInt(this.state.zone_id, 10);
            shops = shops.filter(s => s.zone_id === zId);
        }
        return shops;
    }

    get filteredSegmentsL2() {
        if (!this.state.segment_l1) return [];
        const pId = parseInt(this.state.segment_l1, 10);
        return this.state.segments_l2.filter(s => s.parent_id === pId);
    }
    get filteredSegmentsL3() {
        if (!this.state.segment_l2) return [];
        const pId = parseInt(this.state.segment_l2, 10);
        return this.state.segments_l3.filter(s => s.parent_id === pId);
    }
    get filteredSegmentsL4() {
        if (!this.state.segment_l3) return [];
        const pId = parseInt(this.state.segment_l3, 10);
        return this.state.segments_l4.filter(s => s.parent_id === pId);
    }

    async refresh() {
        await Promise.all([this.fetch_data(), this.fetch_comparison()]);
        if (this.is_mounted) {
            await this.render_all_charts();
        }
    }

    _init_comparison_periods() {
        const today = new Date();
        const fmt_m = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;

        if (this.state.comparison_mode === 'year') {
            if (!this.state.comparison_period1) {
                this.state.comparison_period1 = String(today.getFullYear() - 1);
            }
            if (!this.state.comparison_period2) {
                this.state.comparison_period2 = String(today.getFullYear());
            }
        } else {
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
            let seg_id = null;
            if (this.state.segment_l4) seg_id = parseInt(this.state.segment_l4, 10);
            else if (this.state.segment_l3) seg_id = parseInt(this.state.segment_l3, 10);
            else if (this.state.segment_l2) seg_id = parseInt(this.state.segment_l2, 10);
            else if (this.state.segment_l1) seg_id = parseInt(this.state.segment_l1, 10);

            const data = await this.orm.call('pos.order', 'get_comparison_data', [
                this.state.comparison_mode,
                this.state.comparison_period1,
                this.state.comparison_period2,
                this.state.config_id   ? parseInt(this.state.config_id, 10)   : null,
                this.state.province_id ? parseInt(this.state.province_id, 10) : null,
                this.state.city_id     ? parseInt(this.state.city_id, 10)     : null,
                this.state.zone_id     ? parseInt(this.state.zone_id, 10)     : null,
                seg_id,
                this.state.segment_type || null,
                this.state.category_id ? parseInt(this.state.category_id, 10) : null,
                this.state.amount_min  ? parseFloat(this.state.amount_min)    : null,
                this.state.amount_max  ? parseFloat(this.state.amount_max)    : null,
            ]);
            this.state.comparison_result = data;
        } catch (error) {
            console.error("Comparison Fetch Error:", error);
        }
    }

    async fetch_data() {
        const args = this._filter_args();
        // the queries don't depend on each other: sent together, the dashboard
        // waits for the slowest one instead of the sum of all of them
        const call = (method) => this.orm.call('pos.order', method, args);
        const [result, data, top_products_amount, treasury, products_by_category, category_time_series] =
            await Promise.all([
                call('get_refund_details'),
                call('get_details'),
                call('get_top_products_by_amount'),
                call('get_treasury_stats'),
                call('get_products_by_category_group'),
                call('get_category_group_time_series'),
            ]);

        this.state.total_sale         = result['total_sale'];
        this.state.total_order_count  = (result['total_order_count'] || 0).toLocaleString('en-US');
        this.state.total_refund_count = (result['total_refund_count'] || 0).toLocaleString('en-US');
        this.state.total_session      = (result['total_session'] || 0).toLocaleString('en-US');
        this.state.today_refund_total = (result['today_refund_total'] || 0).toLocaleString('en-US');
        this.state.today_sale         = (result['today_sale'] || 0).toLocaleString('en-US');

        this.state.payment_details = data['payment_details'];
        this.state.top_salesperson = data['salesperson'];
        this.state.selling_product = data['selling_product'];

        this.state.top_products_amount = top_products_amount;

        this.state.cheque_count   = (treasury.cheque_count   || 0).toLocaleString('en-US');
        this.state.deposit_count  = (treasury.deposit_count  || 0).toLocaleString('en-US');
        this.state.transfer_count = (treasury.transfer_count || 0).toLocaleString('en-US');
        
        this.state.products_by_category = products_by_category;
        this.state.category_time_series = category_time_series;
    }

    async onchange_province() {
        this.state.city_id = null;
        this.state.zone_id = null;
        this.state.config_id = null;
        await this.refresh();
    }

    async onchange_city() {
        this.state.zone_id = null;
        this.state.config_id = null;
        await this.refresh();
    }

    async onchange_zone() {
        this.state.config_id = null;
        await this.refresh();
    }

    async onchange_segment_l1() {
        this.state.segment_l2 = null;
        this.state.segment_l3 = null;
        this.state.segment_l4 = null;
        await this.refresh();
    }
    async onchange_segment_l2() {
        this.state.segment_l3 = null;
        this.state.segment_l4 = null;
        await this.refresh();
    }
    async onchange_segment_l3() {
        this.state.segment_l4 = null;
        await this.refresh();
    }

    async onchange_filter() {
        await this.refresh();
    }

    async clear_filter() {
        this.state.config_id   = null;
        this.state.province_id = null;
        this.state.city_id     = null;
        this.state.zone_id     = null;
        this.state.segment_l1  = null;
        this.state.segment_l2  = null;
        this.state.segment_l3  = null;
        this.state.segment_l4  = null;
        this.state.segment_type = '';
        this.state.category_id = null;
        this.state.amount_min  = null;
        this.state.amount_max  = null;
        this.state.date_from   = '';
        this.state.date_to     = '';
        
        // Clear saved state so it doesn't reload on next visit
        sessionStorage.removeItem('pos_dashboard_filter_state');
        sessionStorage.removeItem('pos_dashboard_scroll');
        
        await this.refresh();
    }

    async set_quick_date(type) {
        const today = new Date();
        const yyyy = today.getFullYear();
        const month = today.getMonth();

        if (type === 'this_month') {
            this.state.date_from = this._fmt_date(new Date(yyyy, month, 1));
            this.state.date_to   = this._fmt_date(new Date(yyyy, month + 1, 0));
        } else if (type === 'last_month') {
            this.state.date_from = this._fmt_date(new Date(yyyy, month - 1, 1));
            this.state.date_to   = this._fmt_date(new Date(yyyy, month, 0));
        } else if (type === 'this_year') {
            this.state.date_from = `${yyyy}-01-01`;
            this.state.date_to   = `${yyyy}-12-31`;
        } else if (type === 'today') {
            const d = this._fmt_date(today);
            this.state.date_from = d;
            this.state.date_to   = d;
        }
        await this.refresh();
    }

    _fmt_date(d) {
        const yyyy = d.getFullYear();
        const mm = String(d.getMonth() + 1).padStart(2, '0');
        const dd = String(d.getDate()).padStart(2, '0');
        return `${yyyy}-${mm}-${dd}`;
    }

    _filter_args() {
        const num = (v) => (v === null || v === undefined || v === '') ? null : parseFloat(v);
        
        let effective_segment_id = null;
        if (this.state.segment_l4) effective_segment_id = parseInt(this.state.segment_l4, 10);
        else if (this.state.segment_l3) effective_segment_id = parseInt(this.state.segment_l3, 10);
        else if (this.state.segment_l2) effective_segment_id = parseInt(this.state.segment_l2, 10);
        else if (this.state.segment_l1) effective_segment_id = parseInt(this.state.segment_l1, 10);

        return [
            this.state.config_id   ? parseInt(this.state.config_id, 10)   : null,
            this.state.date_from   || null,
            this.state.date_to     || null,
            this.state.province_id ? parseInt(this.state.province_id, 10) : null,
            this.state.city_id     ? parseInt(this.state.city_id, 10)     : null,
            this.state.zone_id     ? parseInt(this.state.zone_id, 10)     : null,
            effective_segment_id,
            this.state.segment_type || null,
            this.state.category_id ? parseInt(this.state.category_id, 10) : null,
            num(this.state.amount_min),
            num(this.state.amount_max),
        ];
    }

    // ---------------- charts ----------------
    load_sales_chart(option) {
        const self = this;
        const ctx = $("#canvas_1");
        if (!ctx.length) return;

        const args = this._filter_args();

        return this.orm.call('pos.order', 'get_department', [option, ...args])
            .then(function (arrays) {
                const data = {
                    labels: arrays[1],
                    datasets: [{
                        label: arrays[2],
                        data: arrays[0],
                        backgroundColor: [
                            "rgba(255, 99, 132,1)", "rgba(54, 162, 235,1)",
                            "rgba(75, 192, 192,1)", "rgba(153, 102, 255,1)",
                            "rgba(10,20,30,1)",
                        ],
                        borderWidth: 1,
                    }],
                };
                const options = {
                    responsive: true, maintainAspectRatio: false,
                    plugins: { legend: { display: true, position: "bottom" } },
                };
                if (self._charts.sales_chart) self._charts.sales_chart.destroy();
                self._charts.sales_chart = new Chart(ctx, { type: "bar", data, options });
            });
    }

    onclick_pos_sales(ev) {
        const option = $(ev.target).val();
        if (!option) return;
        this.state.sales_period = option;
        this.load_sales_chart(option);
    }

    async render_all_charts() {
        // each chart loads its own data and draws on its own canvas
        await Promise.all([
            this.render_top_customer_graph(),
            this.render_top_product_graph(),
            this.render_product_category_graph(),
            this.load_sales_chart(this.state.sales_period || 'pos_hourly_sales'),
        ]);
    }

    render_top_customer_graph() {
        const self = this;
        const ctx = $(".top_customer");
        if (!ctx.length) return;

        return this.orm.call('pos.order', 'get_the_top_customer', this._filter_args())
            .then(function (arrays) {
                const data = {
                    labels: arrays[1].map(l => l && l.length > 22 ? l.substring(0, 22) + '…' : (l || '')),
                    datasets: [{
                        data: arrays[0],
                        backgroundColor: [
                            "rgb(148, 22, 227)", "rgba(54, 162, 235)",
                            "rgba(75, 192, 192)", "rgba(153, 102, 255)",
                            "rgba(10,20,30)",   "rgba(255, 99, 132)",
                        ],
                        borderColor: "#fff", borderWidth: 2,
                    }],
                };
                const options = {
                    responsive: true, maintainAspectRatio: false,
                    legend: { display: true, position: 'right', labels: { font: { size: 10 }, padding: 6 } },
                    tooltip: { callbacks: { label: function (ctx) { return (arrays[1][ctx.dataIndex] || '') + ': ' + ctx.parsed.toLocaleString('en-US'); } } },
                };
                if (self._charts.top_customer) self._charts.top_customer.destroy();
                self._charts.top_customer = new Chart(ctx, { type: "pie", data, options });
            });
    }

    render_top_product_graph() {
        const self = this;
        const ctx = $(".top_selling_product");
        if (!ctx.length) return;

        return this.orm.call('pos.order', 'get_the_top_products', this._filter_args())
            .then(function (arrays) {
                const data = {
                    labels: arrays[2].map(l => l && l.length > 30 ? l.substring(0, 30) + '…' : (l || '')),
                    datasets: [
                        { label: 'Sales', data: arrays[0], backgroundColor: 'rgba(67, 233, 123, 0.85)', minBarLength: 4 },
                        { label: 'Refunds', data: arrays[1], backgroundColor: 'rgba(255, 106, 136, 0.85)', minBarLength: 4 },
                    ],
                };
                const options = {
                    responsive: true, maintainAspectRatio: false, indexAxis: 'y',
                    scales: { x: { stacked: false, ticks: { callback: v => Number(v).toLocaleString('en-US') } } },
                    plugins: { legend: { position: "bottom" } },
                };
                if (self._charts.top_products) self._charts.top_products.destroy();
                self._charts.top_products = new Chart(ctx, { type: "bar", data, options });
            });
    }

    render_product_category_graph() {
        const self = this;
        const ctx = $(".top_product_categories");
        if (!ctx.length) return;

        return this.orm.call('pos.order', 'get_the_top_categories', this._filter_args())
            .then(function (arrays) {
                const data = {
                    labels: arrays[2].map(l => l && l.length > 30 ? l.substring(0, 30) + '…' : (l || '')),
                    datasets: [
                        { label: 'Sales', data: arrays[0], backgroundColor: 'rgba(67, 233, 123, 0.85)', minBarLength: 4 },
                        { label: 'Refunds', data: arrays[1], backgroundColor: 'rgba(255, 106, 136, 0.85)', minBarLength: 4 },
                    ],
                };
                const options = {
                    responsive: true, maintainAspectRatio: false, indexAxis: 'y',
                    scales: { x: { stacked: false, ticks: { callback: v => Number(v).toLocaleString('en-US') } } },
                    plugins: { legend: { position: "bottom" } },
                };
                if (self._charts.top_categories) self._charts.top_categories.destroy();
                self._charts.top_categories = new Chart(ctx, { type: "bar", data, options });
            });
    }

    // ---------------- view all actions ----------------
    open_view_all(type) {
        let res_model = type === 'products' ? 'product.template' : 'product.category';
        let name = type === 'products' ? 'All Products' : 'All Product Categories';
        this.actionService.doAction({
            name: name, type: 'ir.actions.act_window', res_model: res_model,
            views: [[false, 'list'], [false, 'form']], target: 'current',
        });
    }

    open_treasury_orders(ttype) {
        const args = this._filter_args();
        this.orm.call('pos.order', 'action_get_treasury_orders', [ttype, ...args])
            .then(action => { this.actionService.doAction(action); });
    }

    // ------------------------------------------------------------------
    // Build the domain that mirrors the dashboard's current filters
    // ------------------------------------------------------------------
    getFilterDomain(model) {
        const domain = [];
        if (this.state.config_id) domain.push(['config_id', '=', parseInt(this.state.config_id, 10)]);

        const isSession = model === 'pos.session';
        const dateField = isSession ? 'start_at' : 'date_order';

        // Date filter
        if (this.state.date_from) domain.push([dateField, '>=', this.state.date_from + ' 00:00:00']);
        if (this.state.date_to)   domain.push([dateField, '<=', this.state.date_to + ' 23:59:59']);

        // Amount and Category filters (only apply to pos.order)
        if (!isSession) {
            if (this.state.category_id) {
                domain.push(['lines.product_id.categ_id', 'child_of', parseInt(this.state.category_id, 10)]);
            }
            if (this.state.amount_min) {
                domain.push(['amount_total', '>=', parseFloat(this.state.amount_min)]);
            }
            if (this.state.amount_max) {
                domain.push(['amount_total', '<=', parseFloat(this.state.amount_max)]);
            }
        }

        // Analytic filters (Province, City, Zone, Segment)
        let seg_id = null;
        if (this.state.segment_l4) seg_id = parseInt(this.state.segment_l4, 10);
        else if (this.state.segment_l3) seg_id = parseInt(this.state.segment_l3, 10);
        else if (this.state.segment_l2) seg_id = parseInt(this.state.segment_l2, 10);
        else if (this.state.segment_l1) seg_id = parseInt(this.state.segment_l1, 10);

        let active_analytic_ids = [];
        if (this.state.province_id) active_analytic_ids.push(parseInt(this.state.province_id, 10));
        if (this.state.city_id) active_analytic_ids.push(parseInt(this.state.city_id, 10));
        if (this.state.zone_id) active_analytic_ids.push(parseInt(this.state.zone_id, 10));
        if (seg_id) active_analytic_ids.push(seg_id);

        if (active_analytic_ids.length > 0) {
            let or_domains = [];
            for (let id of active_analytic_ids) {
                // Build the OR domains to match the backend's _get_order_domain logic
                or_domains.push(['config_id.analytic_account_id', 'child_of', id]);
                if (!isSession) {
                    or_domains.push(['session_id.analytic_account_id', 'child_of', id]);
                    or_domains.push(['analytic_account_id', 'child_of', id]);
                }
                or_domains.push(['user_id.employee_id.analytic_account_id', 'child_of', id]);
            }
            let op_count = or_domains.length - 1;
            if (op_count > 0) {
                let ops = new Array(op_count).fill('|');
                domain.push(...ops, ...or_domains);
            } else {
                domain.push(...or_domains);
            }
        }
        return domain;
    }

    // ---------------- tile click actions ----------------
    pos_order_today(e) {
        const date = new Date();
        const yesterday = new Date(date.getTime());
        yesterday.setDate(date.getDate() - 1);
        e.stopPropagation(); e.preventDefault();
        
        // Add filter domain so list view matches the KPI count
        const filterDomain = this.getFilterDomain('pos.order');
        this.actionService.doAction({
            name: _t("Today Order"), type: 'ir.actions.act_window', res_model: 'pos.order',
            views: [[false, 'list'], [false, 'form']],
            domain: [['date_order', '<=', date], ['date_order', '>=', yesterday], ...filterDomain], 
            target: 'current',
        });
    }

    pos_refund_orders(e) {
        e.stopPropagation(); e.preventDefault();
        const filterDomain = this.getFilterDomain('pos.order');
        this.actionService.doAction({
            name: _t("Refund Orders"), type: 'ir.actions.act_window', res_model: 'pos.order',
            views: [[false, 'list'], [false, 'form']],
            domain: [['amount_total', '<', 0.0], ...filterDomain], 
            target: 'current',
        });
    }

    pos_refund_today_orders(e) {
        const date = new Date();
        const yesterday = new Date(date.getTime());
        yesterday.setDate(date.getDate() - 1);
        e.stopPropagation(); e.preventDefault();
        const filterDomain = this.getFilterDomain('pos.order');
        this.actionService.doAction({
            name: _t("Refund Orders"), type: 'ir.actions.act_window', res_model: 'pos.order',
            views: [[false, 'list'], [false, 'form']],
            domain: [['amount_total', '<', 0.0], ['date_order', '<=', date], ['date_order', '>=', yesterday], ...filterDomain], 
            target: 'current',
        });
    }

    pos_order(e) {
        e.stopPropagation(); e.preventDefault();
        const filterDomain = this.getFilterDomain('pos.order');
        this.actionService.doAction({
            name: _t("Total Order"), type: 'ir.actions.act_window', res_model: 'pos.order',
            views: [[false, 'list'], [false, 'form']],
            domain: [...filterDomain], 
            target: 'current',
        });
    }

    pos_session(e) {
        e.stopPropagation(); e.preventDefault();
        const filterDomain = this.getFilterDomain('pos.session');
        this.actionService.doAction({
            name: _t("sessions"), type: 'ir.actions.act_window', res_model: 'pos.session',
            views: [[false, 'list'], [false, 'form']],
            domain: [...filterDomain], 
            target: 'current',
        });
    }
    printDashboard() { printDashboardElement(this.el, "Dashboard Report"); }

}

PosDashboard.template = 'PosDashboard';
registry.category("actions").add("pos_order_menu", PosDashboard);
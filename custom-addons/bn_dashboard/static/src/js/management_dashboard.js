/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const actionRegistry = registry.category("actions");

class ManagementDashboard extends Component {
    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({
            cards: [], loading: true, groupedOpen: true, otherOpen: false,
            dateFrom: "", dateTo: "", provinceId: "", cityId: "", zoneId: "", shopId: "",
            segmentType: "", categoryId: "", amountMin: "", amountMax: "",
            segmentL1: "", segmentL2: "", segmentL3: "", segmentL4: "",
            options: { provinces: [], cities: [], zones: [], shops: [], categories: [], segments_l1: [], segments_l2: [], segments_l3: [], segments_l4: [] },
        });
        onWillStart(async () => {
            try {
                const [hierarchy, shops, categories] = await Promise.all([
                    this.orm.call("pos.order", "get_location_hierarchy", []),
                    this.orm.call("pos.order", "get_shops", []),
                    this.orm.call("pos.order", "get_pos_categories", []),
                ]);
                this.state.options = { ...hierarchy, shops, categories };
            } catch (error) {
                console.warn("Management Dashboard: segment filters unavailable", error);
            }
            await this.loadCards();
        });
    }

    get groupedCards() { return this.state.cards.filter(card => card.grouped); }
    get otherCards() { return this.state.cards.filter(card => !card.grouped); }

    async loadCards() {
        this.state.loading = true;
        try {
            this.state.cards = await this.orm.call("bn.management.dashboard", "get_cards", [], {
                date_from: this.state.dateFrom || false,
                date_to: this.state.dateTo || false,
                province_id: this.state.provinceId || false,
                city_id: this.state.cityId || false,
                zone_id: this.state.zoneId || false,
                config_id: this.state.shopId || false,
                category_id: this.state.categoryId || false,
                amount_min: this.state.amountMin !== "" ? this.state.amountMin : false,
                amount_max: this.state.amountMax !== "" ? this.state.amountMax : false,
                segment_type: this.state.segmentType || false,
                segment_l1: this.state.segmentL1 || false,
                segment_l2: this.state.segmentL2 || false,
                segment_l3: this.state.segmentL3 || false,
                segment_l4: this.state.segmentL4 || false,
            });
        } catch (error) {
            console.error("Management Dashboard: failed to load cards", error);
            this.state.cards = [];
        } finally {
            this.state.loading = false;
        }
    }

    get filteredCities() {
        return this.state.options.cities.filter(x => !this.state.provinceId || String(x.province_id) === String(this.state.provinceId));
    }
    get filteredZones() {
        return this.state.options.zones.filter(x => !this.state.cityId || String(x.city_id) === String(this.state.cityId));
    }
    get filteredShops() {
        return this.state.options.shops.filter(x => (!this.state.provinceId || String(x.province_id) === String(this.state.provinceId)) &&
            (!this.state.cityId || String(x.city_id) === String(this.state.cityId)) &&
            (!this.state.zoneId || String(x.zone_id) === String(this.state.zoneId)));
    }
    get filteredSegmentsL2() { return this.getSegmentOptions('segments_l2', this.state.segmentL1); }
    get filteredSegmentsL3() { return this.getSegmentOptions('segments_l3', this.state.segmentL2); }
    get filteredSegmentsL4() { return this.getSegmentOptions('segments_l4', this.state.segmentL3); }

    setDatePreset(preset) {
        const today = new Date();
        const fmt = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
        let from = new Date(today.getFullYear(), today.getMonth(), today.getDate());
        if (preset === 'month') from = new Date(today.getFullYear(), today.getMonth(), 1);
        if (preset === 'last_month') from = new Date(today.getFullYear(), today.getMonth() - 1, 1);
        if (preset === 'year') from = new Date(today.getFullYear(), 0, 1);
        let to = new Date(today.getFullYear(), today.getMonth(), today.getDate());
        if (preset === 'last_month') to = new Date(today.getFullYear(), today.getMonth(), 0);
        this.state.dateFrom = fmt(from); this.state.dateTo = fmt(to); this.loadCards();
    }

    clearFilters() {
        Object.assign(this.state, { dateFrom: '', dateTo: '', provinceId: '', cityId: '', zoneId: '', shopId: '',
            segmentType: '', segmentL1: '', segmentL2: '', segmentL3: '', segmentL4: '', categoryId: '', amountMin: '', amountMax: '' });
        this.loadCards();
    }

    onFilterChange(field, value) {
        this.state[field] = value;
        if (field === "provinceId") { this.state.cityId = this.state.zoneId = this.state.shopId = ""; }
        if (field === "cityId") { this.state.zoneId = this.state.shopId = ""; }
        if (field === "zoneId") this.state.shopId = "";
        if (field === "segmentL1") this.state.segmentL2 = this.state.segmentL3 = this.state.segmentL4 = "";
        if (field === "segmentL2") this.state.segmentL3 = this.state.segmentL4 = "";
        if (field === "segmentL3") this.state.segmentL4 = "";
        this.loadCards();
    }

    getSegmentOptions(level, parentId) {
        const values = this.state.options[level] || [];
        return parentId ? values.filter(item => String(item.parent_id) === String(parentId)) : values;
    }

    openDashboard(card) {
        if (card.key === "purchase") {
            this.action.doAction({
                type: "ir.actions.act_window",
                name: "Purchase Orders",
                res_model: "purchase.order",
                views: [[false, "list"], [false, "form"]],
                domain: [["state", "in", ["purchase", "done"]]],
                target: "current",
            });
            return;
        }
        this.action.doAction({ type: "ir.actions.client", tag: card.tag, name: card.title });
    }

    onMetricClick(metric, card) {
        // OWL requires every t-on-* expression to resolve to a function.
        // Metrics without an action are informational and intentionally do nothing.
        if (!metric || !metric.action) {
            return;
        }
        return this.openMetric(metric, card);
    }

    openMetric(metric, card) {
        if (metric.action) {
            this.action.doAction({
                type: "ir.actions.act_window", name: metric.action.name,
                res_model: metric.action.model, views: [[false, "list"], [false, "form"]],
                domain: metric.action.domain || [], target: "current",
            });
            return;
        }
        this.openDashboard(card);
    }
}

ManagementDashboard.template = "bn_dashboard.ManagementDashboard";
actionRegistry.add("management_dashboard", ManagementDashboard);

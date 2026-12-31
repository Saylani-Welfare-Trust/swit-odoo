/** @odoo-module **/
import { printManagementDashboard } from "./management_print_utils";
import { Component, onWillStart, useState, useRef } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const actionRegistry = registry.category("actions");

class ManagementDashboard extends Component {
    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.rootRef = useRef("root");
        this._loadingPromises = {};

        this.state = useState({
            cards: [],
            loading: true,
            groupedOpen: false,
            otherOpen: false,
            livestockShowAmount: false,
            cardOpen: {},
            cardLoaded: {},
            cardLoading: {},
            provinceId: "",
            cityId: "",
            zoneId: "",
            locationId: "",
            segmentType: "",
            categoryId: "",
            segmentL1: "",
            segmentL2: "",
            segmentL3: "",
            segmentL4: "",
            dateFrom: "",
            dateTo: "",
            datePreset: "",
            options: {
                provinces: [],
                cities: [],
                zones: [],
                locations: [],
                categories: [],
                segments_l1: [],
                segments_l2: [],
                segments_l3: [],
                segments_l4: [],
            },
        });

        onWillStart(async () => {
            try {
                const [hierarchy, categories] = await Promise.all([
                    this.orm.call("pos.order", "get_location_hierarchy", []),
                    this.orm.call("pos.order", "get_pos_categories", []),
                ]);
                this.state.options = {
                    ...hierarchy,
                    locations: hierarchy.locations || [],
                    categories,
                };
            } catch (error) {
                console.warn("Management Dashboard: segment filters unavailable", error);
            }
            await this.loadCards();
        });
    }

    toggleLivestockAmount() {
        this.state.livestockShowAmount =
            !this.state.livestockShowAmount;
    }

    getLivestockMetricValue(metric) {
        if (this.state.livestockShowAmount) {
            return metric.amount || "Rs. 0.00";
        }
        return metric.value ?? 0;
    }

    getCardMetrics(card) {
        if (card.key !== "livestock") {
            return card.metrics || [];
        }

        const metrics = card.metrics || [];

        // Hide the inactive purchase metric.
        return metrics.filter((metric) => {
            if (this.state.livestockShowAmount) {
                return metric.label !== "Purchase Quantity";
            }

            return metric.label !== "Purchase Amount";
        });
    }

    get groupedCards() {
        return this.state.cards.filter((card) => card.grouped);
    }
    get otherCards() {
        return this.state.cards.filter((card) => !card.grouped);
    }

    _filterParams() {
        return {
            province_id: this.state.provinceId || false,
            city_id: this.state.cityId || false,
            zone_id: this.state.zoneId || false,
            location_id: this.state.locationId || false,
            category_id: this.state.categoryId || false,
            segment_type: this.state.segmentType || false,
            segment_l1: this.state.segmentL1 || false,
            segment_l2: this.state.segmentL2 || false,
            segment_l3: this.state.segmentL3 || false,
            segment_l4: this.state.segmentL4 || false,
            date_from: this.state.dateFrom || false,
            date_to: this.state.dateTo || false,
        };
    }

    async loadCards() {
        this.state.loading = true;

        const previouslyOpen = Object.keys(this.state.cardOpen || {}).filter(
            (key) => this.state.cardOpen[key]
        );

        try {
            this.state.cards = await this.orm.call(
                "bn.management.dashboard",
                "get_cards",
                [],
                { ...this._filterParams(), card_keys: [] }
            );

            const availableKeys = new Set(this.state.cards.map((c) => c.key));
            const newCardOpen = {};
            for (const key of previouslyOpen) {
                if (availableKeys.has(key)) {
                    newCardOpen[key] = true;
                }
            }
            this.state.cardOpen = newCardOpen;
            this.state.cardLoaded = {};
            this.state.cardLoading = {};
            this._loadingPromises = {};
        } catch (error) {
            console.error("Management Dashboard: failed to load cards", error);
            this.state.cards = [];
            this.state.cardOpen = {};
        } finally {
            this.state.loading = false;
        }

        await Promise.all(
            Object.keys(this.state.cardOpen)
                .filter((key) => this.state.cardOpen[key])
                .map((key) => this.loadCardMetrics(key, true))
        );

        const anyGroupedOpen = this.state.cards.some(
            (c) => c.grouped && this.state.cardOpen[c.key]
        );
        const anyOtherOpen = this.state.cards.some(
            (c) => !c.grouped && this.state.cardOpen[c.key]
        );
        if (anyGroupedOpen) this.state.groupedOpen = true;
        if (anyOtherOpen) this.state.otherOpen = true;
    }

    async loadCardMetrics(key, force = false) {
        if (this._loadingPromises && this._loadingPromises[key]) {
            return this._loadingPromises[key];
        }
        if (this.state.cardLoading[key] || (this.state.cardLoaded[key] && !force)) {
            return Promise.resolve();
        }

        this.state.cardLoading[key] = true;

        const promise = (async () => {
            try {
                const result = await this.orm.call(
                    "bn.management.dashboard",
                    "get_cards",
                    [],
                    { ...this._filterParams(), card_keys: [key] }
                );
                const loaded = result.find((card) => card.key === key);
                if (loaded) {
                    const index = this.state.cards.findIndex((card) => card.key === key);
                    if (index >= 0) this.state.cards[index] = loaded;
                    this.state.cardLoaded[key] = true;
                }
            } catch (error) {
                console.error(`Management Dashboard: failed to load ${key}`, error);
            } finally {
                this.state.cardLoading[key] = false;
                if (this._loadingPromises) delete this._loadingPromises[key];
            }
        })();

        this._loadingPromises = this._loadingPromises || {};
        this._loadingPromises[key] = promise;
        return promise;
    }

    get filteredCities() {
        return this.state.options.cities.filter(
            (x) =>
                !this.state.provinceId ||
                String(x.province_id) === String(this.state.provinceId)
        );
    }
    get filteredZones() {
        return this.state.options.zones.filter(
            (x) =>
                !this.state.cityId || String(x.city_id) === String(this.state.cityId)
        );
    }
    get filteredLocations() {
        return this.state.options.locations.filter(
            (x) =>
                (!this.state.provinceId ||
                    String(x.province_id) === String(this.state.provinceId)) &&
                (!this.state.cityId ||
                    String(x.city_id) === String(this.state.cityId)) &&
                (!this.state.zoneId || String(x.zone_id) === String(this.state.zoneId))
        );
    }
    get filteredSegmentsL2() {
        return this.getSegmentOptions("segments_l2", this.state.segmentL1);
    }
    get filteredSegmentsL3() {
        return this.getSegmentOptions("segments_l3", this.state.segmentL2);
    }
    get filteredSegmentsL4() {
        return this.getSegmentOptions("segments_l4", this.state.segmentL3);
    }

    setDatePreset(preset) {
        const today = new Date();
        const fmt = (d) =>
            `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(
                d.getDate()
            ).padStart(2, "0")}`;

        let from = new Date(today.getFullYear(), today.getMonth(), today.getDate());
        let to = new Date(today.getFullYear(), today.getMonth(), today.getDate());

        if (preset === "month") {
            from = new Date(today.getFullYear(), today.getMonth(), 1);
        } else if (preset === "last_month") {
            from = new Date(today.getFullYear(), today.getMonth() - 1, 1);
            to = new Date(today.getFullYear(), today.getMonth(), 0);
        } else if (preset === "year") {
            from = new Date(today.getFullYear(), 0, 1);
        } else if (preset === "last_year") {
            from = new Date(today.getFullYear() - 1, 0, 1);
            to = new Date(today.getFullYear() - 1, 11, 31);
        }

        this.state.dateFrom = fmt(from);
        this.state.dateTo = fmt(to);
        this.state.datePreset = preset;
        this.loadCards();
    }

    clearFilters() {
        Object.assign(this.state, {
            provinceId: "",
            cityId: "",
            zoneId: "",
            locationId: "",
            segmentType: "",
            segmentL1: "",
            segmentL2: "",
            segmentL3: "",
            segmentL4: "",
            categoryId: "",
            dateFrom: "",
            dateTo: "",
            datePreset: "",
        });
        this.loadCards();
    }

    onFilterChange(field, value) {
        this.state[field] = value;
        if (field === "provinceId") {
            this.state.cityId = this.state.zoneId = this.state.locationId = "";
        }
        if (field === "cityId") {
            this.state.zoneId = this.state.locationId = "";
        }
        if (field === "zoneId") this.state.locationId = "";
        if (field === "segmentL1") {
            this.state.segmentL2 = this.state.segmentL3 = this.state.segmentL4 = "";
        }
        if (field === "segmentL2") {
            this.state.segmentL3 = this.state.segmentL4 = "";
        }
        if (field === "segmentL3") this.state.segmentL4 = "";
        this.loadCards();
    }

    getSegmentOptions(level, parentId) {
        const values = this.state.options[level] || [];
        return parentId
            ? values.filter((item) => String(item.parent_id) === String(parentId))
            : values;
    }

    toggleGrouped() {
        this.state.groupedOpen = !this.state.groupedOpen;
    }
    toggleOther() {
        this.state.otherOpen = !this.state.otherOpen;
    }

    async toggleCard(key) {
        const opening = !this.state.cardOpen[key];
        this.state.cardOpen[key] = opening;
        if (opening) await this.loadCardMetrics(key);
    }

    async refreshCard(key) {
        await this.loadCardMetrics(key, true);
    }

    /**
     * Print All: expand both groups, open every card, load all metrics,
     * wait for render, then print and restore the previous state.
     */
    async printDashboard() {
        const prevGrouped = this.state.groupedOpen;
        const prevOther = this.state.otherOpen;
        const prevCardOpen = { ...this.state.cardOpen };

        this.state.groupedOpen = true;
        this.state.otherOpen = true;
        const allOpen = {};
        for (const card of this.state.cards) {
            allOpen[card.key] = true;
        }
        this.state.cardOpen = allOpen;

        // Await every card's metrics (in-flight requests are reused)
        await Promise.all(
            this.state.cards.map((card) => this.loadCardMetrics(card.key, false))
        );

        // Wait for OWL to render the expanded cards and metrics
        await new Promise((resolve) =>
            requestAnimationFrame(() => requestAnimationFrame(resolve))
        );

        const rootEl =
            (this.rootRef && this.rootRef.el) ||
            document.querySelector(".o_management_dashboard");
        printManagementDashboard(
            rootEl,
            "Management Dashboard Report",
            () => {
                this.state.groupedOpen = prevGrouped;
                this.state.otherOpen = prevOther;
                this.state.cardOpen = prevCardOpen;
            }
        );
    }

    async printCard(key) {
        await this.loadCardMetrics(key, false);
        this.state.cardOpen[key] = true;
        await new Promise((resolve) =>
            requestAnimationFrame(() => requestAnimationFrame(resolve))
        );
        const rootEl =
            (this.rootRef && this.rootRef.el) ||
            document.querySelector(".o_management_dashboard");
        const cardEl = rootEl && rootEl.querySelector(`[data-card-key="${key}"]`);
        if (cardEl) {
            printManagementDashboard(cardEl, `${key} Dashboard Report`);
        }
    }

    openDashboard(card) {
        if (card.key === "purchase") {
            this.action.doAction({
                type: "ir.actions.act_window",
                name: "Purchase Orders",
                res_model: "purchase.order",
                view_mode: "list,form",
                views: [
                    [false, "list"],
                    [false, "form"],
                ],
                domain: [["state", "in", ["purchase", "done"]]],
                target: "current",
            });
            return;
        }
        this.action.doAction({
            type: "ir.actions.client",
            tag: card.tag,
            name: card.title,
        });
    }

    onMetricClick(metric, card) {
        if (!metric || !metric.action) {
            return;
        }
        return this.openMetric(metric, card);
    }

    openMetric(metric, card) {
        if (metric.action) {
            this.action.doAction({
                type: "ir.actions.act_window",
                name: metric.action.name,
                res_model: metric.action.model,
                view_mode: "list,form",
                views: [
                    [false, "list"],
                    [false, "form"],
                ],
                domain: metric.action.domain || [],
                target: "current",
            });
            return;
        }
        this.openDashboard(card);
    }
}

ManagementDashboard.template = "bn_dashboard.ManagementDashboard";
actionRegistry.add("management_dashboard", ManagementDashboard);
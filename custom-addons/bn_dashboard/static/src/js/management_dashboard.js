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
            dateFrom: "", dateTo: "", segmentType: "",
            segmentL1: "", segmentL2: "", segmentL3: "", segmentL4: "",
            options: { segments_l1: [], segments_l2: [], segments_l3: [], segments_l4: [] },
        });
        onWillStart(async () => {
            try {
                this.state.options = await this.orm.call("bn.management.dashboard", "get_filter_options", []);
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

    onFilterChange(field, value) {
        this.state[field] = value;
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

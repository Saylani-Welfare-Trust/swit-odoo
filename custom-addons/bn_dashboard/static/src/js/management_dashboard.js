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
            cards: [],
            loading: true,
        });

        onWillStart(async () => {
            await this.loadCards();
        });
    }

    async loadCards() {
        this.state.loading = true;
        try {
            this.state.cards = await this.orm.call(
                "bn.management.dashboard", "get_cards", []
            );
        } catch (e) {
            console.error("Management Dashboard: failed to load cards", e);
            this.state.cards = [];
        } finally {
            this.state.loading = false;
        }
    }

    formatAmount(amount) {
        const value = Number(amount || 0);
        return value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }

    openDashboard(card) {
        this.action.doAction({
            type: "ir.actions.client",
            tag: card.tag,
            name: card.title,
        });
    }
}

ManagementDashboard.template = "bn_dashboard.ManagementDashboard";
actionRegistry.add("management_dashboard", ManagementDashboard);

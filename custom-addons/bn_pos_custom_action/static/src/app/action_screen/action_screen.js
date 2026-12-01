/** @odoo-module */

import { AbstractAwaitablePopup } from "@point_of_sale/app/popup/abstract_awaitable_popup";
import { _t } from "@web/core/l10n/translation";
import { usePos } from "@point_of_sale/app/store/pos_hook";
import { useService } from "@web/core/utils/hooks";

export class ActionScreen extends AbstractAwaitablePopup {
    static template = "bn_pos_custom_action.ActionScreen";

    setup() {
        super.setup();
        this.pos = usePos();
        this.orm = useService("orm");
        this.popup = useService("popup");
        this.report = useService("report");
        this.notification = useService("notification");
        // Own the numpad buffer while open, so stray keystrokes can't edit the order line underneath
        useService("number_buffer").use();
    }

    /**
     * The order has products (else an action settles a record: no donor needed)
     */
    get checkProduct() {
        return this.pos.get_order().get_orderlines().length > 0;
    }

    canCancel() {
        return true;
    }

    async cancel() {
        if (this.canCancel()) {
            super.cancel();
        }
    }

    /**
     * Open the popup of an action and close this Actions menu once it is done:
     * confirmed, or the order was recorded and replaced by a new one (the
     * popups close themselves that way on success).
     */
    async openActionPopup(Popup, props) {
        // Close the Actions menu once the action did something: confirmed, a new order,
        // or lines / donor added to this one (some popups close themselves by cancel)
        const order = this.pos.get_order();
        const snapshot = (o) => o ? JSON.stringify([o.get_orderlines().map((l) => [l.cid, l.get_quantity(), l.get_unit_price()]), o.get_partner()?.id]) : '';
        const before = snapshot(order);
        const { confirmed } = await this.popup.add(Popup, props);
        const current = this.pos.get_order();
        if (confirmed || current !== order || snapshot(current) !== before) {
            this.cancel();
        }
    }

    prepareOrderLines(orderLines) {
        return orderLines.map(line => ({
            product_id: line.product.id,
            quantity: line.quantity,
            price: line.price,
            remarks: line.customerNote,
        }));
    }
}
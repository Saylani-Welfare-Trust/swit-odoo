/** @odoo-module **/

import { ReceivingPopup } from "@bn_pos_custom_action/app/receiving_popup/receiving_popup";
import { patch } from "@web/core/utils/patch";


// Qurbani booking (action_type 'qb'): prints the cow / goat distribution slips
// of the booking still to be delivered.
patch(ReceivingPopup.prototype, {
    async confirmProgram(selectedOrder) {
        if (this.action_type !== "qb") {
            return super.confirmProgram(...arguments);
        }
        selectedOrder.set_receive_voucher(false);
        try {
            let found = false;
            for (const model of ["qurbani.cow.distribution", "qurbani.goat.distribution"]) {
                const records = await this.orm.searchRead(
                    model,
                    [["qurbani_order_no", "=", this.state.record_number], ["state", "not in", ["delivered", "not_applicable"]]],
                    ["id"]
                );
                if (records.length) {
                    found = true;
                    const action = await this.orm.call(model, "action_print_report", [records.map((r) => r.id)]);
                    await this.env.services.action.doAction(action);
                }
            }
            if (!found) {
                this.notification.add("No pending distribution records found", { type: "danger" });
                return true;
            }
            this._closeConfirmed();
        } catch (error) {
            this.handleProcessingError(error);
        }
        return true;
    },
});

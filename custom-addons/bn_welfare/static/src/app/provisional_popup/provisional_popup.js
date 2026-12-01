/** @odoo-module **/

import { ProvisionalPopup } from "@bn_pos_custom_action/app/provisional_popup/provisional_popup";
import { patch } from "@web/core/utils/patch";


// Direct Deposit of an order loaded from a Welfare request: the deposit pays
// the welfare lines loaded on the order.
patch(ProvisionalPopup.prototype, {
    getSourceRequest(extraData) {
        const wf = extraData.welfare;
        if (wf && wf.record_number) {
            return {
                source_request_type: "Welfare",
                source_request_no: wf.record_number,
                source_welfare_line_ids: wf.welfare_line_ids || [],
                source_welfare_recurring_line_ids: wf.recurring_line_ids || [],
            };
        }
        return super.getSourceRequest(...arguments);
    },

    getSourceRequestPayload() {
        const payload = super.getSourceRequestPayload(...arguments);
        if (this.state.source_request_type === "Welfare") {
            payload.source_welfare_line_ids = this.state.source_welfare_line_ids || [];
            payload.source_welfare_recurring_line_ids = this.state.source_welfare_recurring_line_ids || [];
        }
        return payload;
    },
});

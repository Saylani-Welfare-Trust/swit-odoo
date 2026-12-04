/** @odoo-module **/

// Vendor bills: "Delete" (gear menu of the form) only on a draft bill, and
// only for a Purchase Administrator or an Accounting user. The server refuses
// the rest too (account.move._unlink_vendor_bill_draft_only).

import { AccountMoveController } from "@account/components/account_move_form/account_move_form";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { onWillStart } from "@odoo/owl";

patch(AccountMoveController.prototype, {
    setup() {
        super.setup(...arguments);
        const user = useService("user");
        this.bnCanDeleteBills = false;
        onWillStart(async () => {
            const [admin, billing] = await Promise.all([
                user.hasGroup("purchase.group_purchase_manager"),
                user.hasGroup("account.group_account_invoice"),
            ]);
            this.bnCanDeleteBills = admin || billing;
        });
    },

    getStaticActionMenuItems() {
        const items = super.getStaticActionMenuItems(...arguments);
        if (items.delete) {
            const isAvailable = items.delete.isAvailable;
            items.delete.isAvailable = () => {
                const data = this.model.root.data;
                if (!["in_invoice", "in_refund"].includes(data.move_type)) {
                    return isAvailable();
                }
                return isAvailable() && data.state === "draft" && this.bnCanDeleteBills;
            };
        }
        return items;
    },
});

/** @odoo-module **/

// Vendor bills: "Delete" (gear menu of the form, Actions menu of the list) only
// on draft bills, and only for a Purchase Administrator or an Accounting user.
// The server refuses the rest too (account.move._check_vendor_bill_unlink).

import { AccountMoveController } from "@account/components/account_move_form/account_move_form";
import { AccountMoveListController } from "@account/components/bills_upload/bills_upload";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { onWillStart } from "@odoo/owl";

const BILLS = ["in_invoice", "in_refund"];

function bnDeleteRights(controller) {
    const user = useService("user");
    controller.bnCanDeleteBills = false;
    onWillStart(async () => {
        const [admin, billing] = await Promise.all([
            user.hasGroup("purchase.group_purchase_manager"),
            user.hasGroup("account.group_account_invoice"),
        ]);
        controller.bnCanDeleteBills = admin || billing;
    });
}

patch(AccountMoveListController.prototype, {
    setup() {
        super.setup(...arguments);
        bnDeleteRights(this);
    },

    getStaticActionMenuItems() {
        const items = super.getStaticActionMenuItems(...arguments);
        if (items.delete) {
            const isAvailable = items.delete.isAvailable;
            items.delete.isAvailable = () => {
                const bills = this.model.root.selection.filter((r) => BILLS.includes(r.data.move_type));
                if (!bills.length) {
                    return isAvailable();
                }
                // a state not loaded in this list: left to the server's check
                return isAvailable() && this.bnCanDeleteBills
                    && bills.every((r) => r.data.state === undefined || r.data.state === "draft");
            };
        }
        return items;
    },
});

patch(AccountMoveController.prototype, {
    setup() {
        super.setup(...arguments);
        bnDeleteRights(this);
    },

    getStaticActionMenuItems() {
        const items = super.getStaticActionMenuItems(...arguments);
        if (items.delete) {
            const isAvailable = items.delete.isAvailable;
            items.delete.isAvailable = () => {
                const data = this.model.root.data;
                if (!BILLS.includes(data.move_type)) {
                    return isAvailable();
                }
                return isAvailable() && data.state === "draft" && this.bnCanDeleteBills;
            };
        }
        return items;
    },
});

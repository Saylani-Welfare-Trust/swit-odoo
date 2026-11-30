/** @odoo-module */

import { ORM } from "@web/core/orm_service";
import { patch } from "@web/core/utils/patch";
import { registry } from "@web/core/registry";

import { DeleteRemarksDialog } from "./delete_remarks_dialog";

// set when the service starts: the dialog service and the models whose
// documents are deleted with remarks
const bridge = { dialog: null, models: null };

registry.category("services").add("bn_soft_delete", {
    dependencies: ["dialog"],
    start(env, { dialog }) {
        bridge.dialog = dialog;
    },
});

function askRemarks(count) {
    return new Promise((resolve) => {
        bridge.dialog.add(DeleteRemarksDialog, {
            count,
            confirm: (remarks) => resolve(remarks),
            cancel: () => resolve(null),
        });
    });
}

patch(ORM.prototype, {
    /**
     * Every Delete of the screens (list, form, kanban) comes here: the
     * documents of the BytesNode modules are deleted with remarks instead.
     * Cancelling the remarks deletes nothing (false, as a refused delete).
     */
    async unlink(model, ids, kwargs = {}) {
        if (!bridge.models) {
            bridge.models = new Set(await this.call("bn.deleted.record", "get_soft_delete_models", []));
        }
        if (!bridge.dialog || !bridge.models.has(model) || !ids.length) {
            return super.unlink(...arguments);
        }
        const remarks = await askRemarks(ids.length);
        if (remarks === null) {
            return false;
        }
        return this.call(model, "bn_soft_delete", [ids, remarks], kwargs);
    },
});

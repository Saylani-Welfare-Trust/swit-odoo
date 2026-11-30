/** @odoo-module */

import { Component, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";

/** Asks why the documents are deleted: Delete stays disabled until remarks are entered. */
export class DeleteRemarksDialog extends Component {
    static template = "bn_soft_delete.DeleteRemarksDialog";
    static components = { Dialog };
    static props = {
        count: Number,
        confirm: Function,
        cancel: Function,
        close: Function,
    };

    setup() {
        this.state = useState({ remarks: "" });
        this.title = _t("Delete with Remarks");
    }

    get canConfirm() {
        return Boolean(this.state.remarks.trim());
    }

    onConfirm() {
        if (!this.canConfirm) {
            return;
        }
        this.props.confirm(this.state.remarks.trim());
        this.props.close();
    }

    onCancel() {
        this.props.cancel();
        this.props.close();
    }
}

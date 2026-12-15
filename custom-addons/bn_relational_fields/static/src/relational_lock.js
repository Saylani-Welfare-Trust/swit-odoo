/** @odoo-module **/
/**
 * Every many2one / many2many field, in Odoo's views and ours, only selects
 * existing records: no "Create", no "Create and edit...", no link to open the
 * record, no "New" in the "Search More..." dialog, and many2many list rows
 * don't open. Settings > Relational Fields turns it off (session flag).
 */
import { patch } from "@web/core/utils/patch";
import { session } from "@web/session";
import { Field } from "@web/views/fields/field";
import { X2ManyField } from "@web/views/fields/x2many/x2many_field";

const LOCKED_TYPES = ["many2one", "many2many"];

export function isRelationalLockOn() {
    return session.bn_relational_lock !== false;
}

/** The props of a many2one / many2many widget with creation and opening removed. */
export function lockRelationalProps(props) {
    const locked = { ...props };
    for (const key of ["canCreate", "canQuickCreate", "canCreateEdit", "canOpen", "canWrite"]) {
        if (key in locked) {
            locked[key] = false;
        }
    }
    if (locked.crudOptions) {
        // many2many shown as a list: "Add a line" still selects, but the dialog has no "New"
        locked.crudOptions = { ...locked.crudOptions, create: false, createEdit: false };
    }
    return locked;
}

patch(Field.prototype, {
    get fieldComponentProps() {
        const props = super.fieldComponentProps;
        // this.type is the widget name (e.g. many2many_tags): read the field's own type
        const field = this.props.record.fields[this.props.name];
        if (isRelationalLockOn() && field && LOCKED_TYPES.includes(field.type)) {
            return lockRelationalProps(props);
        }
        return props;
    },
});

patch(X2ManyField.prototype, {
    async openRecord(record) {
        if (this.isMany2Many && isRelationalLockOn()) {
            return;
        }
        return super.openRecord(...arguments);
    },
});

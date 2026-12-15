/** @odoo-module **/
import { lockRelationalProps } from "@bn_relational_fields/relational_lock";

QUnit.module("bn_relational_fields", () => {
    QUnit.test("many2one props lose create, create-edit, open and write", (assert) => {
        const props = lockRelationalProps({
            canCreate: true, canQuickCreate: true, canCreateEdit: true, canOpen: true,
            canWrite: true, placeholder: "x",
        });
        assert.deepEqual(props, {
            canCreate: false, canQuickCreate: false, canCreateEdit: false, canOpen: false,
            canWrite: false, placeholder: "x",
        });
    });

    QUnit.test("many2many list keeps select but has no New", (assert) => {
        const props = lockRelationalProps({ crudOptions: { link: true, create: true } });
        assert.deepEqual(props.crudOptions, { link: true, create: false, createEdit: false });
    });

    QUnit.test("props without those keys are left as they are", (assert) => {
        assert.deepEqual(lockRelationalProps({ readonly: true }), { readonly: true });
    });
});

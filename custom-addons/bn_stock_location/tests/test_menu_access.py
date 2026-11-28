from odoo.tests import TransactionCase, tagged

# Roles that only show an app's menu: they are always given with a role that
# opens it, so they need no access of their own.
MENU_ONLY = {
    'bn_audit_trail.group_audit_trail_root',
    'bn_donation_home_service.donation_home_service_menu_group',
    'bn_rider_shift.rider_shift_root_group',
}
# Known and to be fixed with their user manuals (Kitchen, Livestock, Procurement)
PENDING = {
    ('bn_kitchen.issuance_request_menu', 'bn_kitchen.kitchen_user_group'),
    ('bn_kitchen.issuance_request_menu', 'bn_kitchen.kitchen_audit_group'),
    ('bn_kitchen.ration_packing_menu', 'bn_kitchen.kitchen_user_group'),
    ('bn_kitchen.ration_packing_menu', 'bn_kitchen.kitchen_audit_group'),
    ('bn_livestock_slaugther.custom_product_types_menu', 'bn_livestock_slaugther.livestock_slaugther_admin_group'),
    ('bn_procurement_finance.menu_treasury_bills_queue', 'bn_procurement_finance.group_finance'),
    ('bn_procurement_finance.menu_treasury_bills_queue', 'bn_procurement_finance.group_treasury'),
}


@tagged('post_install', '-at_install')
class TestMenuAccess(TransactionCase):
    """A role that is shown a bn menu can open it: it can read the menu's model."""

    def test_menu_models_readable(self):
        Menu = self.env['ir.ui.menu'].with_context(**{'active_test': False, 'ir.ui.menu.full_list': True})
        menus = Menu.search([]).filtered(lambda m: m.action and m.action._name == 'ir.actions.act_window')
        Users = self.env['res.users'].with_context(no_reset_password=True)
        base = self.env.ref('base.group_user')
        users, failing = {}, []
        for menu in menus:
            menu_xid = menu.get_external_id().get(menu.id, '')
            model = menu.action.res_model
            if not menu_xid.startswith('bn_') or model not in self.env:
                continue
            for group in menu.groups_id:
                group_xid = group.get_external_id().get(group.id, '')
                if group_xid in MENU_ONLY or (menu_xid, group_xid) in PENDING:
                    continue
                if group not in users:
                    users[group] = Users.create({'name': group_xid, 'login': 'tma_%s' % group.id,
                                                 'groups_id': [(6, 0, (base | group).ids)]})
                if not self.env[model].with_user(users[group]).check_access_rights('read', raise_exception=False):
                    failing.append('%s (%s) for %s' % (menu.complete_name, model, group_xid))
        self.assertFalse(failing, "menus their roles cannot open")

import importlib.util

from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, tagged


def _migration(version):
    path = '%s/migrations/%s/post-migrate.py' % (get_module_path('bn_access_right'), version)
    spec = importlib.util.spec_from_file_location('bn_access_right_migration_%s' % version.replace('.', '_'), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install')
class TestStandardAccess(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Users = cls.env['res.users'].with_context(no_reset_password=True)

    def _user(self, login, *groups):
        return self.Users.create({'name': login, 'login': login, 'groups_id': [
            (6, 0, [self.env.ref('base.group_user').id] + [self.env.ref(g).id for g in groups])]})

    def _sees(self, user, menu_xmlid):
        return self.env.ref(menu_xmlid).id in self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()

    def test_a_role_alone_does_not_open_the_app(self):
        """POS, Purchase and Attendances open for their Menu group only."""
        for menu, role, menu_group in (
                ('point_of_sale.menu_point_root', 'point_of_sale.group_pos_manager', 'custom_pos_menu_group'),
                ('purchase.menu_purchase_root', 'purchase.group_purchase_manager', 'custom_purchase_menu_group'),
                ('hr_attendance.menu_hr_attendance_root', 'hr_attendance.group_hr_attendance_manager',
                 'custom_attendance_menu_group')):
            user = self._user('acl_%s' % menu_group, role)
            self.assertFalse(self._sees(user, menu), '%s without its Menu group' % menu)
            user.groups_id = [(4, self.env.ref('bn_access_right.' + menu_group).id)]
            self.assertTrue(self._sees(user, menu), '%s with its Menu group' % menu)

    def test_purchase_audit_keeps_the_purchase_menu(self):
        audit = self.env.ref('bn_purchase_audit.group_purchase_audit', raise_if_not_found=False)
        if not audit:
            self.skipTest('Purchase Audit is not installed')
        self.assertIn(audit, self.env.ref('purchase.menu_purchase_root').groups_id)

    def test_master_data_read_only_for_the_app_managers(self):
        managers = self._user('acl_managers', 'mrp.group_mrp_manager', 'stock.group_stock_manager',
                              'sales_team.group_sale_manager', 'purchase.group_purchase_manager',
                              'point_of_sale.group_pos_manager', 'hr_expense.group_hr_expense_team_approver',
                              'base.group_partner_manager')
        for model in ('product.category', 'product.attribute', 'product.attribute.value', 'uom.uom',
                      'uom.category', 'res.partner.category', 'res.partner.bank'):
            Model = self.env[model].with_user(managers)
            self.assertTrue(Model.check_access_rights('read', raise_exception=False), model)
            for operation in ('write', 'create', 'unlink'):
                self.assertFalse(Model.check_access_rights(operation, raise_exception=False),
                                 '%s: %s by an app manager' % (model, operation))

    def test_master_data_groups_create_and_change(self):
        product_mdc = self._user('acl_product_mdc', 'bn_access_right.custom_inventory_product_group')
        contact_mdc = self._user('acl_contact_mdc', 'bn_access_right.custom_contact_group')
        for user, models in ((product_mdc, ('product.category', 'product.attribute', 'product.attribute.value',
                                            'uom.uom', 'uom.category')),
                             (contact_mdc, ('res.partner', 'res.partner.category', 'res.partner.bank'))):
            for model in models:
                Model = self.env[model].with_user(user)
                for operation in ('read', 'write', 'create'):
                    self.assertTrue(Model.check_access_rights(operation, raise_exception=False),
                                    '%s: %s by %s' % (model, operation, user.login))
                self.assertFalse(Model.check_access_rights('unlink', raise_exception=False),
                                 '%s: nobody but the administrator deletes it' % model)
        # and they really do it
        unit = self.env['uom.uom'].with_user(product_mdc).create({
            'name': 'ACL Bag', 'category_id': self.env.ref('uom.product_uom_categ_unit').id,
            'uom_type': 'bigger', 'factor_inv': 25})
        self.assertEqual(unit.name, 'ACL Bag')
        bank = self.env['res.partner.bank'].with_user(contact_mdc).create({
            'acc_number': 'ACL-0001', 'partner_id': self.env.company.partner_id.id})
        self.assertEqual(bank.acc_number, 'ACL-0001')
        # a tag is also a profile type: Profile Management sets up its views,
        # which needs its Manager as well (as with Contact Creation before)
        profile_manager = self.env.ref('bn_profile_management.profile_management_manager_group',
                                       raise_if_not_found=False)
        if profile_manager:
            contact_mdc.groups_id = [(4, profile_manager.id)]
        tag = self.env['res.partner.category'].with_user(contact_mdc).create({'name': 'ACL Tag'})
        self.assertEqual(tag.name, 'ACL Tag')

    def test_migration_gives_the_menus_to_who_saw_the_app(self):
        cashier = self._user('acl_cashier', 'point_of_sale.group_pos_user')
        buyer = self._user('acl_buyer', 'purchase.group_purchase_user')
        officer = self._user('acl_officer', 'hr_attendance.group_hr_attendance_officer')
        plain = self._user('acl_plain')
        pos_menu = self.env.ref('bn_access_right.custom_pos_menu_group')
        self.assertNotIn(cashier, pos_menu.users)
        _migration('17.0.1.2.0').migrate(self.env.cr, '17.0.1.1.2')
        self.assertIn(cashier, pos_menu.users)
        self.assertIn(buyer, self.env.ref('bn_access_right.custom_purchase_menu_group').users)
        self.assertIn(officer, self.env.ref('bn_access_right.custom_attendance_menu_group').users)
        self.assertNotIn(cashier, self.env.ref('bn_access_right.custom_purchase_menu_group').users)
        for menu_group in ('custom_pos_menu_group', 'custom_purchase_menu_group', 'custom_attendance_menu_group'):
            self.assertNotIn(plain, self.env.ref('bn_access_right.' + menu_group).users)
        self.assertTrue(self._sees(cashier, 'point_of_sale.menu_point_root'), 'the cashier keeps the app')

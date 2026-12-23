from odoo.tests import TransactionCase, tagged
from odoo.tools import convert_file

# menu -> (custom group, standard groups the menu must not keep)
MENUS = {
    'hr.menu_hr_root': ('custom_employees_menu_group',
                        ['hr.group_hr_manager', 'hr.group_hr_user', 'base.group_user']),
    'base.menu_management': ('custom_app_menu_group', ['base.group_system']),
    'contacts.menu_contacts': ('custom_contacts_menu_group',
                               ['base.group_user', 'base.group_partner_manager']),
    'spreadsheet_dashboard.spreadsheet_dashboard_menu_root': ('custom_dashboard_menu_group', []),
    'account.menu_finance': ('custom_accounting_menu_group',
                             ['account.group_account_readonly', 'account.group_account_invoice']),
    'hr_expense.menu_hr_expense_root': ('custom_expense_menu_group', []),
    'stock.menu_stock_root': ('custom_inventory_menu_group',
                              ['stock.group_stock_manager', 'stock.group_stock_user']),
    'stock.menu_warehouse_report': ('custom_inventory_reporting_menu_group',
                                    ['stock.group_stock_manager']),
    'mrp.menu_mrp_root': ('custom_manufacturing_menu_group',
                          ['mrp.group_mrp_user', 'mrp.group_mrp_manager']),
    'sale.sale_menu_root': ('custom_sale_menu_group', []),
    'point_of_sale.menu_point_root': ('custom_pos_menu_group',
                                      ['point_of_sale.group_pos_manager', 'point_of_sale.group_pos_user']),
    'purchase.menu_purchase_root': ('custom_purchase_menu_group',
                                    ['purchase.group_purchase_manager', 'purchase.group_purchase_user']),
    'hr_attendance.menu_hr_attendance_root': ('custom_attendance_menu_group',
                                              ['hr_attendance.group_hr_attendance_officer']),
}


@tagged('post_install', '-at_install')
class TestMenuGroups(TransactionCase):

    def _menu(self, xmlid):
        return self.env.ref(xmlid).with_context(bn_not_kept=True)

    def _reload(self):
        convert_file(self.env, 'bn_access_right', 'views/menu.xml', {},
                     mode='update', noupdate=False)

    def test_menus_custom_group_without_standard_groups(self):
        for xmlid, (custom, standard) in MENUS.items():
            groups = self.env.ref(xmlid).groups_id
            self.assertIn(self.env.ref('bn_access_right.' + custom), groups, xmlid)
            for std in standard:
                self.assertNotIn(self.env.ref(std), groups, '%s keeps %s' % (xmlid, std))

    def test_update_removes_standard_groups_again(self):
        """The standard module re-adds its groups when it is updated; loading
        this module afterwards takes them away again (Employees menu)."""
        menu = self._menu('hr.menu_hr_root')
        menu.write({'groups_id': [(4, self.env.ref(g).id) for g in MENUS['hr.menu_hr_root'][1]]})
        self._reload()
        self.assertEqual(menu.groups_id,
                         self.env.ref('bn_access_right.custom_employees_menu_group'))

    def test_apps_menu_after_install_request_clears_groups(self):
        """base_install_request empties the Apps menu groups (visible to all)."""
        menu = self._menu('base.menu_management')
        menu.write({'groups_id': [(5, 0, 0)]})
        self._reload()
        self.assertEqual(menu.groups_id,
                         self.env.ref('bn_access_right.custom_app_menu_group'))

    def test_update_keeps_groups_of_other_modules_and_admin(self):
        """Updating this module alone must not take away groups that other
        modules or the administrator gave the same menus."""
        extra = self.env['res.groups'].create({'name': 'Extra menu group'})
        menu = self._menu('account.menu_finance')
        report = self._menu('stock.menu_warehouse_report')
        before_menu = menu.groups_id | extra
        before_report = report.groups_id | extra
        menu.write({'groups_id': [(4, extra.id)]})
        report.write({'groups_id': [(4, extra.id)]})
        self._reload()
        self.assertEqual(menu.groups_id, before_menu)
        self.assertEqual(report.groups_id, before_report)

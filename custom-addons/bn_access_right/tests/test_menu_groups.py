from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMenuGroups(TransactionCase):

    def test_employees_menu_only_custom_group(self):
        """After (re)loading the module, the Employees menu keeps only the
        custom Employees menu group, not the default HR groups."""
        menu = self.env.ref('hr.menu_hr_root')
        custom = self.env.ref('bn_access_right.custom_employees_menu_group')
        self.assertEqual(menu.groups_id, custom)

    def test_employees_menu_reload_resets_default_groups(self):
        """Simulate hr re-adding its default groups (as its menuitem does on
        update), then reload bn_access_right's menu file: only the custom
        group must remain."""
        from odoo.tools import convert_file
        menu = self.env.ref('hr.menu_hr_root')
        menu.with_context(bn_not_kept=True).write({'groups_id': [
            (4, self.env.ref('hr.group_hr_manager').id),
            (4, self.env.ref('hr.group_hr_user').id),
        ]})
        convert_file(self.env, 'bn_access_right', 'views/menu.xml', {},
                     mode='update', noupdate=False)
        self.assertEqual(
            menu.groups_id,
            self.env.ref('bn_access_right.custom_employees_menu_group'))

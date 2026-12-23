import importlib.util

from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDashboardMenu(TransactionCase):

    def _user(self, login, *groups):
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login,
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id] + [self.env.ref(g).id for g in groups])]})

    def _sees_app(self, user):
        return self.env.ref('bn_dashboard.menu_dashboard_root').id in \
            self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()

    def test_the_app_opens_for_its_menu_group(self):
        user = self._user('dash_menu_treasury', 'bn_dashboard.group_treasury_dashboard_user')
        self.assertEqual(self.env.ref('bn_dashboard.menu_dashboard_root').groups_id,
                         self.env.ref('bn_dashboard.group_dashboard_menu'))
        self.assertFalse(self._sees_app(user), 'a dashboard alone does not open the app')
        user.groups_id = [(4, self.env.ref('bn_dashboard.group_dashboard_menu').id)]
        self.assertTrue(self._sees_app(user))

    def test_migration_gives_the_menu_to_dashboard_users(self):
        treasury = self._user('dash_menu_mig', 'bn_dashboard.group_treasury_dashboard_user')
        plain = self._user('dash_menu_plain')
        path = '%s/migrations/17.0.1.3.0/post-migrate.py' % get_module_path('bn_dashboard')
        spec = importlib.util.spec_from_file_location('bn_dashboard_migration_17_0_1_3_0', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, '17.0.1.2.1')
        menu = self.env.ref('bn_dashboard.group_dashboard_menu')
        self.assertIn(treasury, menu.users)
        self.assertNotIn(plain, menu.users)
        self.assertTrue(self._sees_app(treasury))

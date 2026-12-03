from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestUpgradeGuard(TransactionCase):
    """A module copied to the server without its upgrade is reported at start."""

    def test_reports_module_behind_its_code(self):
        Module = self.env['ir.module.module']
        self.assertNotIn('bn_master_setup', Module._bn_outdated_modules(), 'this database is upgraded')
        self.env.cr.execute("UPDATE ir_module_module SET latest_version = '17.0.0.0.1' WHERE name = 'bn_master_setup'")
        self.assertIn('bn_master_setup', Module._bn_outdated_modules())
        with self.assertLogs('odoo.addons.bn_master_setup.models.upgrade_guard', 'ERROR') as logs:
            Module._register_hook()
        self.assertIn('-u ', logs.output[0])
        self.assertIn('bn_master_setup', logs.output[0])

    def test_silent_when_up_to_date(self):
        with patch.object(type(self.env['ir.module.module']), '_bn_outdated_modules', return_value=[]), \
                self.assertNoLogs('odoo.addons.bn_master_setup.models.upgrade_guard', 'ERROR'):
            self.env['ir.module.module']._register_hook()

from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.bn_relational_fields.models.ir_http import PARAM


@tagged('post_install', '-at_install')
class TestRelationalLock(TransactionCase):

    def _flag(self):
        return self.env['ir.http']._bn_relational_lock()

    def test_lock_on_by_default(self):
        self.env['ir.config_parameter'].sudo().set_param(PARAM, False)
        self.assertTrue(self._flag())

    def test_setting_turns_it_off_and_on(self):
        settings = self.env['res.config.settings'].create({'relational_allow_create_open': True})
        settings.execute()
        self.assertFalse(self._flag())
        settings = self.env['res.config.settings'].create({'relational_allow_create_open': False})
        settings.execute()
        self.assertTrue(self._flag())


@tagged('post_install', '-at_install')
class TestRelationalLockAssets(HttpCase):

    def test_backend_bundle_has_the_patch(self):
        bundle = self.env['ir.qweb']._get_asset_bundle('web.assets_backend')
        paths = [asset.url for asset in bundle.javascripts]
        self.assertTrue(any('bn_relational_fields/static/src/relational_lock.js' in p for p in paths))

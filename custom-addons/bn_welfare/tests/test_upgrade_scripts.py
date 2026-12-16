# -*- coding: utf-8 -*-
import importlib.util
from pathlib import Path

from odoo.tests import TransactionCase, tagged

SCRIPTS = Path(__file__).resolve().parent.parent / 'migrations' / '17.0.1.6.49'


def _script(name):
    spec = importlib.util.spec_from_file_location('bn_welfare_upgrade_%s' % name.replace('-', '_'), SCRIPTS / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install')
class TestWelfareUpgradeScripts(TransactionCase):
    """The 17.0.1.6.49 scripts run on a database upgraded from any earlier
    Welfare (pre_production 17.0.1.6.36, or 17.0.1.6.48 where they were skipped)."""

    def test_scripts_run_on_upgrade_from_earlier_versions(self):
        """Odoo runs a script only when its folder version is above the installed one."""
        self.assertTrue(SCRIPTS.is_dir())
        version = self.env['ir.module.module'].get_module_info('bn_welfare')['version']
        parse = lambda v: tuple(int(x) for x in v.split('.'))
        self.assertGreaterEqual(parse(version), parse('17.0.1.6.49'), 'the module is at or past the scripts folder')

    def test_products_used_by_welfare_lines_are_flagged(self):
        product = self.env['product.product'].create({'name': 'Ration T'})
        product.product_tmpl_id.is_welfare = True
        welfare = self.env['welfare'].create({'donee_id': self.env['res.partner'].create({'name': 'Donee T'}).id})
        self.env['welfare.line'].create({'welfare_id': welfare.id, 'product_id': product.id,
                                         'quantity': 1, 'amount': 100})
        unflagged = self.env['product.product'].create({'name': 'Old Ration T'})
        self.env.flush_all()
        # a line from a Welfare that did not check the flag (pre_production)
        self.env.cr.execute("UPDATE welfare_line SET product_id = %s WHERE welfare_id = %s",
                            [unflagged.id, welfare.id])
        self.env.cr.execute("UPDATE product_template SET is_welfare = FALSE WHERE id = %s",
                            [unflagged.product_tmpl_id.id])
        self.env.cr.execute("UPDATE product_product SET is_welfare = FALSE WHERE id = %s", [unflagged.id])
        untouched = self.env['product.product'].create({'name': 'Unused T'})
        _script('post-30-flag-welfare-products.py').migrate(self.env.cr, '17.0.1.6.36')
        self.env.invalidate_all()
        self.assertTrue(unflagged.product_tmpl_id.is_welfare)
        self.assertTrue(unflagged.is_welfare, 'the stored variant flag follows the template')
        self.assertFalse(untouched.product_tmpl_id.is_welfare, 'products not used by welfare stay as they are')
        # running it again changes nothing
        _script('post-30-flag-welfare-products.py').migrate(self.env.cr, '17.0.1.6.48')

    def test_open_institutions_check_skips_without_institution_data(self):
        """Welfare without institution columns (Development and later): nothing to check."""
        _script('pre-05-open-institutions.py').migrate(self.env.cr, '17.0.1.6.48')
        _script('pre-05-open-institutions.py').migrate(self.env.cr, False)  # fresh install

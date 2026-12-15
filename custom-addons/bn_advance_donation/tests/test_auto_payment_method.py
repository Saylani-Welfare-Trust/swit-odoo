# -*- coding: utf-8 -*-
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAutoPaymentMethod(TransactionCase):
    """The Advance Donation POS payment method is made by the system when a
    session opens: nobody configures it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.company = env.company
        cls.company.advance_donation_account_id = False
        env['product.product'].search([('is_advance_donation', '=', True)]).active = False
        cls.liability = env['account.account'].create({
            'name': 'APM Advance Donation Liability', 'code': 'APM001', 'account_type': 'liability_current'})
        cls.other_liability = env['account.account'].create({
            'name': 'APM Other Liability', 'code': 'APM002', 'account_type': 'liability_current'})
        cls.ad_product = env['product.template'].create({
            'name': 'APM Advance Donation', 'is_advance_donation': True, 'detailed_type': 'service',
            'property_account_income_id': cls.liability.id})

    def _config(self, name):
        bank = self.env['pos.payment.method'].create({'name': '%s Bank' % name, 'receivable_account_id':
                                                      self.company.account_default_pos_receivable_account_id.id})
        return self.env['pos.config'].create({'name': name, 'payment_method_ids': [(6, 0, bank.ids)]})

    def _open(self, config):
        return self.env['pos.session'].create({'config_id': config.id, 'user_id': self.env.uid})

    def _company_methods(self):
        return self.env['pos.payment.method'].with_context(active_test=False).search([
            ('is_advance_donation', '=', True), ('company_id', '=', self.company.id)])

    def test_session_open_adds_method(self):
        self._company_methods().unlink()
        config = self._config('APM Counter')
        self._open(config)
        method = self._company_methods()
        self.assertEqual(len(method), 1)
        self.assertIn(method, config.payment_method_ids)
        self.assertEqual(method.receivable_account_id, self.liability, "the Advance Donation products' account")
        self.assertFalse(method.journal_id)
        self.assertEqual(len(config.payment_method_ids), 2, "the POS keeps its own methods")

    def test_one_method_per_company(self):
        self._company_methods().unlink()
        first, second = self._config('APM One'), self._config('APM Two')
        self._open(first)
        self._open(second)
        method = self._company_methods()
        self.assertEqual(len(method), 1)
        self.assertIn(method, first.payment_method_ids)
        self.assertIn(method, second.payment_method_ids)

    def test_setting_account_wins(self):
        self.company.advance_donation_account_id = self.other_liability
        config = self._config('APM Setting')
        self._open(config)
        method = config.payment_method_ids.filtered('is_advance_donation')
        self.assertEqual(method.receivable_account_id, self.other_liability)

    def test_existing_method_reused(self):
        self._company_methods().unlink()
        manual = self.env['pos.payment.method'].create({
            'name': 'Configured by hand', 'is_advance_donation': True,
            'receivable_account_id': self.liability.id})
        config = self._config('APM Manual')
        self._open(config)
        self.assertEqual(self._company_methods(), manual)
        self.assertIn(manual, config.payment_method_ids)

    def test_account_unknown_session_still_opens(self):
        self._company_methods().unlink()
        self.env['product.template'].create({
            'name': 'APM Second Advance Donation', 'is_advance_donation': True, 'detailed_type': 'service',
            'property_account_income_id': self.other_liability.id})
        with self.assertRaises(UserError):
            self.company._get_advance_donation_account()
        config = self._config('APM Unknown')
        session = self._open(config)
        self.assertTrue(session)
        self.assertFalse(config.payment_method_ids.filtered('is_advance_donation'))
        self.assertFalse(self._company_methods())

    def test_hand_made_method_kept_without_account(self):
        """A method set up by hand before is still used when no account can be found."""
        self._company_methods().unlink()
        self.ad_product.active = False
        manual = self.env['pos.payment.method'].create({
            'name': 'Configured by hand', 'is_advance_donation': True,
            'receivable_account_id': self.other_liability.id})
        config = self._config('APM Kept')
        self._open(config)
        self.assertIn(manual, config.payment_method_ids)
        self.assertEqual(manual.receivable_account_id, self.other_liability)

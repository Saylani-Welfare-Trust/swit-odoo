from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestShariahSync(TransactionCase):
    """The batched Shariah sync: totals to the account and its parents, daily
    balances, carried-over opening balances, flags, switches and Sync Now."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        plan = env['account.analytic.plan'].create({'name': 'SY Segment'})
        Account = env['account.analytic.account']
        cls.parent = Account.create({'name': 'SY Zakat', 'plan_id': plan.id})
        cls.child = Account.create({'name': 'SY Zakat Food', 'plan_id': plan.id, 'parent_id': cls.parent.id})
        cls.other = Account.create({'name': 'SY Sadqa', 'plan_id': plan.id})
        cls.Law = env['shariah.law']
        cls.today = fields.Date.context_today(cls.Law)
        cls.config = env['shariah.law.config'].get_config()
        cls.config.write({'enable_transfer_sync': True, 'stop_on_error': True})

    def _today(self, account):
        return self.Law.search([('analytic_account_id', '=', account.id), ('date', '=', self.today)])

    def _daily(self, account):
        return self.env['shariah.daily.balance'].search([('analytic_account_id', '=', account.id),
                                                          ('date', '=', self.today)])

    def test_account_and_parents_summed_once(self):
        self.Law._apply_changes({self.child.id: dict(self.Law._get_default_record(), pos_donation=100.0)})
        self.Law._apply_changes({self.child.id: dict(self.Law._get_default_record(), pos_donation=50.0, po=-20.0)})
        for account in (self.child, self.parent):
            record = self._today(account)
            self.assertEqual(len(record), 1, account.name)
            self.assertEqual(record.pos_donation_amount, 150.0)
            self.assertEqual(record.po_amount, -20.0)
            self.assertEqual(record.closing_balance, 130.0)
        self.assertEqual(self._daily(self.child).pos_donation, 150.0)
        self.assertFalse(self._daily(self.parent), "the daily balance is the account's own")

    def test_opening_carried_over_a_day_without_record(self):
        self.Law.create({'analytic_account_id': self.other.id, 'date': self.today - timedelta(days=3),
                         'pos_donation_amount': 500.0})
        record = self.Law._today_records([self.other.id])[self.other.id]
        self.assertEqual(record.opening_balance, 500.0, "not 0 because yesterday has no record")
        later = self.Law.create({'analytic_account_id': self.other.id, 'date': self.today + timedelta(days=2)})
        self.assertEqual(later.opening_balance, 500.0)

    def test_daily_reset_keeps_amounts_already_synced(self):
        self.Law._apply_changes({self.other.id: dict(self.Law._get_default_record(), api_donation=70.0)})
        result = self.Law._reset_daily_balances()
        self.assertEqual(self._today(self.other).api_donation_amount, 70.0)
        self.assertGreaterEqual(result['processed_accounts'], 3)
        self.assertTrue(self._today(self.parent), "every account gets its record of the day")
        self.assertEqual(self.Law._reset_daily_balances()['records_created'], 0, 'run twice: nothing new')

    def test_transfers_flagged_and_counted_once(self):
        transfers = self.env['shariah.transfer'].create([
            {'source_analytic_account_id': self.other.id, 'destination_analytic_account_id': self.child.id,
             'amount': amount, 'state': 'posted'} for amount in (30.0, 12.0)])
        self.assertEqual(self.Law._sync_transfers(), {'records_synced': 2})
        self.assertTrue(all(transfers.mapped('is_sync_shariah_law')))
        self.assertEqual(self._today(self.other).transfer_amount, -42.0)
        self.assertEqual(self._today(self.child).transfer_amount, 42.0)
        self.assertEqual(self._today(self.parent).transfer_amount, 42.0)
        self.assertEqual(self.Law._sync_transfers(), {'records_synced': 0})
        self.assertEqual(self._today(self.child).transfer_amount, 42.0, 'not counted twice')
        log = self.env['shariah.law.sync.log'].search([('module_name', '=', 'Transfers (Cron Backup)')], limit=1)
        self.assertEqual((log.status, log.records_synced), ('success', 2))
        self.assertTrue(self.config.last_sync_date)

    def test_switched_off_source_is_skipped(self):
        self.config.enable_transfer_sync = False
        transfer = self.env['shariah.transfer'].create({
            'source_analytic_account_id': self.other.id, 'destination_analytic_account_id': self.child.id,
            'amount': 5.0, 'state': 'posted'})
        self.assertTrue(self.Law._sync_transfers().get('skipped'))
        self.assertFalse(transfer.is_sync_shariah_law)

    def test_excluded_product_with_internal_reference(self):
        product = self.env['product.product'].create({'name': 'Security Deposit', 'default_code': 'SD1'})
        self.assertIn('[SD1]', product.display_name)
        self.assertTrue(self.Law._is_excluded_product(product, {'security deposit'}))
        self.assertFalse(self.Law._is_excluded_product(product, set()))

    def test_sync_frequency_drives_the_scheduled_actions(self):
        crons = self.config._sync_crons()
        self.assertEqual(len(crons), 9)
        self.config.sync_frequency = 'manual'
        self.assertFalse(any(crons.mapped('active')))
        self.assertFalse(self.config.next_sync_date)
        self.config.sync_frequency = 'hourly'
        self.assertTrue(all(crons.mapped('active')))
        self.assertEqual(set(crons.mapped('interval_type')), {'hours'})
        self.assertTrue(self.config.next_sync_date)
        self.config.sync_frequency = 'daily'
        self.assertEqual(set(crons.mapped('interval_type')), {'days'})

    def test_sync_now(self):
        self.env['shariah.transfer'].create({
            'source_analytic_account_id': self.other.id, 'destination_analytic_account_id': self.child.id,
            'amount': 9.0, 'state': 'posted'})
        action = self.config.action_sync_now()
        self.assertEqual(action['tag'], 'display_notification')
        self.assertIn('records synced', action['params']['message'])
        self.assertEqual(self._today(self.child).transfer_amount, 9.0)

    def test_welfare_one_time_and_recurring_lines(self):
        """Welfare sync: one-time and recurring lines (two models) each counted on
        their product's account, disbursed and collected alike; others not."""
        if 'welfare' not in self.env:
            self.skipTest('bn_welfare not installed')
        self.config.enable_welfare_sync = True
        product = self.env['product.product'].create({'name': 'SY Ration', 'analytic_account_id': self.child.id})
        product.product_tmpl_id.is_welfare = True
        donee = self.env['res.partner'].create({'name': 'SY Donee'})
        welfare = self.env['welfare'].create({'donee_id': donee.id, 'order_type': 'recurring'})
        common = {'welfare_id': welfare.id, 'product_id': product.id}
        lines = [
            (self.env['welfare.line'], dict(common, quantity=1, amount=100), 'disbursed'),
            (self.env['welfare.line'], dict(common, quantity=1, amount=40), 'collected'),
            (self.env['welfare.line'], dict(common, quantity=1, amount=7), 'draft'),
            (self.env['welfare.recurring.line'], dict(common, amount=30), 'disbursed'),
            (self.env['welfare.recurring.line'], dict(common, amount=20), 'collected'),
        ]
        for Line, vals, state in lines:
            # the amount follows the product's price on create: set it afterwards
            Line.create(vals).write({'amount': vals['amount'], 'state': state})
        welfare.write({'state': 'disbursed'})
        self.assertEqual(self.Law._sync_welfare(), {'records_synced': 1})
        self.assertEqual(self._today(self.child).welfare_amount, -190.0)
        self.assertTrue(welfare.is_sync_shariah_law)

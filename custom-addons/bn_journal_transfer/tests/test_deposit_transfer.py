from odoo.tests import tagged

from odoo.addons.bn_pos_order.tests.common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestDepositTransfer(PosSessionCase):
    """A closed session's deposit slips go to the bank by Journal Transfer,
    from the account the closing put them on (e.g. Zakat in transit), not
    the POS journal's account. Cash slips are transferred too. A cheque is
    left out: its Clear moves it to the bank, once."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        Account = env['account.account']

        def account(code, name, kind='asset_receivable'):
            return Account.create({'code': code, 'name': name, 'account_type': kind, 'reconcile': kind == 'asset_receivable'})
        cls.zakat_transit = account('JTT101', 'JTT Zakat in transit')
        company = cls.session.company_id
        company.write({
            'account_default_pos_restricted_receivable_account_id': cls.zakat_transit.id,
            'account_default_pos_unrestricted_receivable_account_id': account('JTT102', 'JTT Donation in transit').id,
            'account_default_pos_neutrnal_receivable_account_id': account('JTT103', 'JTT Other in transit').id,
            'restricted_category': 'Zakat', 'unrestricted_category': 'Donation',
            'pos_cheque_clearing_account_id': False,
        })
        cls.pos_account = account('JTT301', 'JTT POS journal account', 'asset_current')
        cls.config.journal_id = env['account.journal'].create({
            'name': 'JTT POS', 'code': 'JTTP', 'type': 'general', 'default_account_id': cls.pos_account.id})
        cls.config.cash_control = True
        cls.meezan_account = account('JTT201', 'JTT Meezan', 'asset_cash')
        cls.meezan = env['account.journal'].create({
            'name': 'JTT Meezan', 'code': 'JTTM', 'type': 'bank', 'default_account_id': cls.meezan_account.id})
        income = account('JTT401', 'JTT Zakat income', 'income')
        cls.zakat = env['product.product'].create({
            'name': 'JTT Zakat', 'detailed_type': 'service', 'taxes_id': [(5,)], 'available_in_pos': True,
            'property_account_income_id': income.id,
            'categ_id': env['product.category'].create({'name': 'Zakat'}).id})
        cls.partner.mobile = '3001112233'

    def _balance(self, account):
        self.env.flush_all()
        lines = self.env['account.move.line'].search([('account_id', '=', account.id), ('parent_state', '=', 'posted')])
        return sum(lines.mapped('balance'))

    def _close(self):
        """Close as the closing screen does: a line per cheque and the
        cashier's slips for the rest, every one deposited to Meezan."""
        session = self.session
        self.env.flush_all()
        lines = {}
        for line in session.get_auto_slip_lines():
            line['bank'] = str(self.meezan.id)
            lines.setdefault(str(line['payment_method_id']), {}).setdefault(line['type'], []).append(line)
        data = session.get_closing_control_data()
        for method in [data['default_cash_details']] + data['other_payment_methods']:
            for kind, amount in (method.get('breakdown') or {}).items():
                done = sum(l['amount'] for l in lines.get(str(method['id']), {}).get(kind, []))
                if round(amount - done, 2):
                    lines.setdefault(str(method['id']), {}).setdefault(kind, []).append(
                        {'amount': amount - done, 'ref': 'SLIP-%s' % method['id'], 'bank': str(self.meezan.id)})
        result = session.close_session_from_ui(lines=lines, cash_counted=0)
        self.assertEqual(result, {'successful': True})
        if session.move_id.state == 'draft':   # Accounts post the closing entry
            session.move_id.action_post()

    def test_slips_transferred_from_their_account(self):
        self.session.action_pos_session_open()
        self._order([(self.cash, 1000)], self.zakat)
        self._order([(self.bank, 2000)], self.zakat)                     # a bank transfer, slip by hand
        cheque_order = self._order([(self.bank, 5000)], self.zakat)
        cheque = self.env['pos.cheque'].create({'name': 'JTT-CHQ', 'bank_name': 'HBL', 'pos_order_id': cheque_order.id})
        cheque_order.pos_cheque_id = cheque
        self._close()
        self.assertEqual(self._balance(self.zakat_transit), 8000, 'the three deposits wait on Zakat in transit')

        Transfer = self.env['journal.transfer']
        Transfer._pull_pos_entries()
        transfers = Transfer.search([('pos_session_id', '=', self.session.id)])
        self.assertEqual(sorted(transfers.mapped('amount')), [1000, 2000], 'the cheque is not transferred')
        self.assertEqual(transfers.account_id, self.zakat_transit)
        self.assertEqual(transfers.dest_journal_id, self.meezan)
        self.assertEqual(set(transfers.mapped('source_journal_id')), {self.cash_journal, self.config.journal_id})
        Transfer._pull_pos_entries()
        self.assertEqual(Transfer.search_count([('pos_session_id', '=', self.session.id)]), 2, 'pulled once')

        transfers.action_transfer()
        self.assertEqual(set(transfers.mapped('state')), {'posted'})
        self.assertEqual(self._balance(self.meezan_account), 3000)
        self.assertEqual(self._balance(self.zakat_transit), 5000, 'only the cheque left, until it clears')
        self.assertEqual(self._balance(self.pos_account), 0, "the POS journal's account is not used")
        self.assertTrue(all(transfers.pos_move_line_id.mapped('reconciled')))

        # the cheque: its Clear moves it to the bank, once
        self.assertEqual(cheque.bank_id, self.meezan)
        cheque.action_clear()
        self.assertEqual(self._balance(self.meezan_account), 8000)
        self.assertEqual(self._balance(self.zakat_transit), 0)
        self.assertEqual(Transfer.search_count([('pos_session_id', '=', self.session.id)]), 2)
        cheque_item = self.session.move_id.line_ids.filtered(lambda l: l.pos_cheque_id == cheque)
        self.assertEqual(cheque_item.balance, 5000)
        self.assertTrue(cheque_item.reconciled, 'matched with the cheque deposit')

    def test_negative_slip_goes_back_out_of_the_bank(self):
        transfer = self.env['journal.transfer'].create({
            'descripiton': 'given back', 'account_id': self.zakat_transit.id, 'amount': -500,
            'source_journal_id': self.config.journal_id.id, 'dest_journal_id': self.meezan.id, 'date': '2026-12-30'})
        transfer.action_transfer()
        self.assertEqual({l.account_id: l.balance for l in transfer.move_id.line_ids},
                         {self.meezan_account: -500, self.zakat_transit: 500})

    def test_upgrade_cancels_draft_cheque_transfers(self):
        self.session.action_pos_session_open()
        cheque_order = self._order([(self.bank, 5000)], self.zakat)
        cheque = self.env['pos.cheque'].create({'name': 'JTT-OLD', 'bank_name': 'HBL', 'pos_order_id': cheque_order.id})
        cheque_order.pos_cheque_id = cheque
        self._order([(self.bank, 700)], self.zakat)
        self._close()
        items = self.session.move_id.line_ids.filtered('bank_journal_id')
        # as closed and pulled before the fix: nothing tagged, a transfer per item, no account
        items.write({'pos_cheque_id': False, 'pos_deposit_session_id': False})
        Transfer = self.env['journal.transfer']
        old = Transfer.create([{
            'pos_move_id': self.session.move_id.id, 'descripiton': item.name, 'amount': item.balance,
            'source_journal_id': self.config.journal_id.id, 'dest_journal_id': self.meezan.id, 'date': item.date,
        } for item in items])
        module = self.env['ir.module.module'].search([('name', '=', 'bn_journal_transfer')])
        module.state = 'to upgrade'
        Transfer._bn_fix_cheque_and_account()
        cheque_transfer = old.filtered(lambda t: t.amount == 5000)
        self.assertEqual(cheque_transfer.state, 'cancel')
        self.assertEqual(items.filtered(lambda l: l.balance == 5000).pos_cheque_id, cheque)
        other = old - cheque_transfer
        self.assertEqual((other.state, other.account_id), ('draft', self.zakat_transit))
        other.action_transfer()
        self.assertEqual(self._balance(self.pos_account), 0)

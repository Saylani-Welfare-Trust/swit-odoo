from odoo.tests import tagged

from .common import DepositTransferCase


@tagged('post_install', '-at_install')
class TestDepositTransfer(DepositTransferCase):
    """A closed session's deposit slips go to the bank by Journal Transfer,
    from the account the closing put them on (e.g. Zakat in transit), not
    the POS journal's account. Cash slips are transferred too. A cheque is
    left out: its Clear moves it to the bank, once."""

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

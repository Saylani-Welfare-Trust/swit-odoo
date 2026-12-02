from odoo.tests import tagged

from odoo.addons.bn_pos_order.tests.common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestChequeDepositLines(PosSessionCase):
    """Closing a session: the deposit lines of the cheques are made from the
    cheques themselves (number and amount); only their bank is chosen."""

    def setUp(self):
        super().setUp()
        Cheque = self.env['pos.cheque']
        self.deposit_bank = self.env['account.journal'].create({'name': 'CHQ Deposit Bank', 'code': 'CHDB', 'type': 'bank'})
        # the account the non-donation slips of the method are deposited to
        self.session.company_id.account_default_pos_neutrnal_receivable_account_id = self.env['account.account'].create({
            'name': 'CHQ Non Donation', 'code': 'CHQND1', 'account_type': 'asset_current'})
        self.orders, self.cheques = self.env['pos.order'], Cheque
        # two donors' cheques may bear the same number
        for amount, bank in ((7000, 'HBL'), (3500, 'MCB')):
            order = self._order([(self.bank, amount)])
            cheque = Cheque.create({'name': '000123', 'bank_name': bank})
            order.pos_cheque_id = cheque
            self.orders |= order
            self.cheques |= cheque
        self._order([(self.bank, 1000)])  # a bank transfer: no cheque, entered by hand

    def test_lines_made_from_the_cheques(self):
        lines = self.session.get_auto_slip_lines()
        self.assertEqual(sorted((l['ref'], l['amount'], l['cheque_bank']) for l in lines),
                         [('000123', 3500, 'MCB'), ('000123', 7000, 'HBL')])
        self.assertEqual({l['payment_method_id'] for l in lines}, {self.bank.id})
        slips = self.env['pos.session.slip'].browse([l['record_id'] for l in lines])
        self.assertEqual(slips.pos_cheque_id, self.cheques)
        self.assertEqual(sum(slips.mapped('amount')), 10500)
        # they add up to the category of the method, the rest (the transfer) by hand
        expected = self.session._compute_closing_details()[self.bank.id]['neutral']
        self.assertEqual(expected - sum(l['amount'] for l in lines), 1000)

    def test_bank_chosen_on_each_cheque_line(self):
        lines = self.session.get_auto_slip_lines()
        Slip = self.env['pos.session.slip']
        for line in lines:
            self.assertEqual(Slip.set_slip_bank(line['record_id'], str(self.deposit_bank.id))['status'], 'success')
            line['bank'] = str(self.deposit_bank.id)
        self.assertEqual(Slip.browse([l['record_id'] for l in lines]).bank_id, self.deposit_bank)
        # what the closing screen sends: the cheque lines and the transfer's slip
        payload = {str(self.bank.id): {'neutral': lines + [{'amount': 1000, 'ref': 'TR-1', 'bank': str(self.deposit_bank.id)}]}}
        slips = self.session._parse_slips(payload)
        self.assertEqual(sum(s[1] for s in slips[self.bank]), 11500)
        self.session._set_cheque_deposit_bank(payload)
        self.assertEqual(self.cheques.bank_id, self.deposit_bank, 'each cheque is deposited to the bank of its line')
        # the bank the cheque is drawn on (written on it) is a different bank: closing never changes it
        self.assertEqual(sorted(self.cheques.mapped('bank_name')), ['HBL', 'MCB'])

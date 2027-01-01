from contextlib import contextmanager

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import DepositTransferCase


@tagged('post_install', '-at_install')
class TestSlipEdit(DepositTransferCase):
    """The deposit slips of a closed session can be changed while its
    journal entry is a draft: the closing screen's rules apply (the slips of
    a category still add up to what was taken), the journal items made from
    them follow, and so the Journal Transfers pulled from them. Once the
    entry is posted the slips cannot be changed."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Journal = cls.env['account.journal']
        cls.meezan.show_in_pos = True
        cls.hbl = Journal.create({'name': 'JTT HBL', 'code': 'JTTH', 'type': 'bank', 'show_in_pos': True})
        cls.other_bank = Journal.create({'name': 'JTT Other', 'code': 'JTTO', 'type': 'bank'})

    @contextmanager
    def _refused(self, message):
        # Odoo's assertRaises rolls the refused change back (a savepoint)
        with self.assertRaises(UserError) as caught:
            yield
        self.assertRegex(str(caught.exception), message)

    def _close_with_slips(self, slips, auto_lines=()):
        """``slips``: [(method, category, amount, slip no)], saved as the
        closing screen saves them (to Meezan), then the session is closed.
        ``auto_lines``: lines of get_auto_slip_lines (cheques), banked too."""
        session = self.session
        Slip = self.env['pos.session.slip']
        lines, records = {}, Slip
        for line in auto_lines:
            line['bank'] = str(self.meezan.id)
            Slip.set_slip_bank(line['record_id'], line['bank'])
            lines.setdefault(str(line['payment_method_id']), {}).setdefault(line['type'], []).append(line)
            records |= Slip.browse(line['record_id'])
        for method, kind, amount, ref in slips:
            res = Slip.create_session_slip(session.id, {
                'bank_id': self.meezan.id, 'payment_method_id': method.id, 'type': kind, 'ref': ref, 'amount': amount})
            self.assertEqual(res['status'], 'success', res)
            lines.setdefault(str(method.id), {}).setdefault(kind, []).append(
                {'amount': amount, 'ref': ref, 'bank': str(self.meezan.id), 'record_id': res['id']})
            records |= Slip.browse(res['id'])
        self.env.flush_all()
        self.assertEqual(session.close_session_from_ui(lines=lines, cash_counted=0), {'successful': True})
        self.assertEqual(session.move_id.state, 'draft', 'Accounts post the entry after checking it')
        return records

    def _transfers(self):
        Transfer = self.env['journal.transfer']
        Transfer._pull_pos_entries()
        return Transfer.search([('pos_session_id', '=', self.session.id)])

    def test_changes_reach_the_entry_and_the_transfers(self):
        self.session.action_pos_session_open()
        self._order([(self.bank, 2000)], self.zakat)
        self._order([(self.cash, 1000)], self.zakat)
        bank1, bank2, cash1, cash2 = self._close_with_slips([
            (self.bank, 'restricted', 1200, 'B-1'), (self.bank, 'restricted', 800, 'B-2'),
            (self.cash, 'restricted', 600, 'C-1'), (self.cash, 'restricted', 400, 'C-2')])
        self.assertTrue(all((bank1 | bank2 | cash1 | cash2).mapped('move_line_id')), 'each slip knows its item')
        self.assertTrue(self.session.slips_editable)

        # amounts moved between the slips of a category, saved together (Edit Deposit Slips)
        self.session.write({'slip_ids': [
            (1, bank1.id, {'amount': 1500, 'slip_no': 'B-1X'}),
            (1, bank2.id, {'amount': 500, 'bank_id': self.hbl.id}),
            (1, cash1.id, {'amount': 700}),
            (1, cash2.id, {'amount': 300, 'slip_no': 'C-2X'}),
        ]})
        self.assertEqual((bank1.move_line_id.balance, bank1.move_line_id.name),
                         (1500, '%s - Zakat - PSC Bank - B-1X' % self.session.name))
        self.assertEqual((bank2.move_line_id.balance, bank2.move_line_id.bank_journal_id), (500, self.hbl))
        # a cash slip: the cash taken out of the drawer follows, its entry posted again
        cash_lines = cash1.move_line_id.move_id.statement_line_id | cash2.move_line_id.move_id.statement_line_id
        self.assertEqual(sorted(cash_lines.mapped('amount')), [-700, -300])
        self.assertEqual(set(cash_lines.move_id.mapped('state')), {'posted'})
        self.assertEqual(cash2.move_line_id.move_id.statement_line_id.payment_ref,
                         '%s - Zakat - PSC Cash - C-2X' % self.session.name)
        self.assertEqual(sum(self.session.statement_line_ids.mapped('amount')), 0,
                         'the drawer still gives out to the slips the 1000 it took')

        # a single slip is checked alone: its category would no longer add up
        with self._refused('total'):
            bank1.amount = 1400
        bank1.slip_no = 'B-1Y'   # number, bank and description change on their own
        self.assertTrue(bank1.move_line_id.name.endswith(' - B-1Y'))

        self.session.move_id.action_post()
        transfers = self._transfers()
        self.assertEqual(sorted((t.amount, t.dest_journal_id.name, t.deposit_slip_no) for t in transfers), [
            (300, 'JTT Meezan', 'C-2X'), (500, 'JTT HBL', 'B-2'), (700, 'JTT Meezan', 'C-1'),
            (1500, 'JTT Meezan', 'B-1Y')])

    def test_closing_rules(self):
        self.session.action_pos_session_open()
        self._order([(self.bank, 2000)], self.zakat)
        self._order([(self.cash, 1000)], self.zakat)
        slip1, slip2, cash = self._close_with_slips([
            (self.bank, 'restricted', 1200, 'B-1'), (self.bank, 'restricted', 800, 'B-2'),
            (self.cash, 'restricted', 1000, 'C-1')])
        for vals, message in [
            ({'bank_id': False}, 'needs the bank'),
            ({'bank_id': self.other_bank.id}, 'Show in POS'),
            ({'slip_no': ''}, 'needs its Deposit Slip No'),
            ({'amount': 0}, 'cannot be zero'),
            ({'pos_payment_method_id': self.cash.id}, 'cannot be changed once its session is closed'),
            ({'type': 'Donation'}, 'cannot be changed once its session is closed'),
        ]:
            with self._refused(message):
                slip1.write(vals)
        with self._refused('total'):
            cash.amount = 900
        with self._refused('must be between 0 and'):
            self.session.write({'slip_ids': [(1, slip1.id, {'amount': 2100}), (1, slip2.id, {'amount': -100})]})
        self.assertEqual(slip1.move_line_id.balance, 1200, 'nothing changed')
        with self._refused('total'):   # removed alone, its category would no longer add up
            slip2.unlink()

    def test_locked_once_the_entry_is_posted(self):
        self.session.action_pos_session_open()
        self._order([(self.bank, 2000)], self.zakat)
        slip, = self._close_with_slips([(self.bank, 'restricted', 2000, 'B-1')])
        self.session.move_id.action_post()
        self.assertTrue(slip.journal_entry_posted)
        self.assertFalse(self.session.slips_editable)
        for vals in ({'bank_id': self.hbl.id}, {'slip_no': 'B-9'}, {'amount': 2000}, {'description': 'late'}):
            with self._refused('is posted'):
                slip.write(vals)

    def test_transfer_pulled_before_the_entry_went_back_to_draft(self):
        self.session.action_pos_session_open()
        self._order([(self.bank, 2000)], self.zakat)
        slip, = self._close_with_slips([(self.bank, 'restricted', 2000, 'B-1')])
        move = self.session.move_id
        move.action_post()
        transfer = self._transfers()
        self.assertEqual(transfer.dest_journal_id, self.meezan)
        move.button_draft()
        slip.write({'bank_id': self.hbl.id, 'slip_no': 'B-2'})
        self.assertEqual((transfer.dest_journal_id, transfer.deposit_slip_no), (self.hbl, 'B-2'))
        transfer.action_transfer()
        with self._refused('already transferred'):
            slip.bank_id = self.meezan

    def test_slip_closed_before_slips_were_linked(self):
        self.session.action_pos_session_open()
        self._order([(self.bank, 2000)], self.zakat)
        slip, = self._close_with_slips([(self.bank, 'restricted', 2000, 'B-1')])
        item = slip.move_line_id
        slip.move_line_id = False
        slip.slip_no = 'B-2'
        self.assertEqual(slip.move_line_id, item, 'matched on its label')
        self.assertTrue(item.name.endswith(' - B-2'))

    def test_cheque_slip(self):
        self.session.action_pos_session_open()
        order = self._order([(self.bank, 5000)], self.zakat)
        cheque = self.env['pos.cheque'].create({'name': 'JTT-CHQ', 'bank_name': 'UBL', 'pos_order_id': order.id})
        order.pos_cheque_id = cheque
        self.env.flush_all()
        slip, = self._close_with_slips([], auto_lines=self.session.get_auto_slip_lines())
        self.assertEqual((slip.pos_cheque_id, cheque.bank_id), (cheque, self.meezan))
        with self._refused("are the cheque's"):
            slip.amount = 4000
        with self._refused("are the cheque's"):
            slip.slip_no = 'OTHER'
        slip.bank_id = self.hbl
        self.assertEqual(slip.move_line_id.bank_journal_id, self.hbl)
        self.assertEqual(cheque.bank_id, self.hbl, 'the cheque is deposited to the bank of its slip')
        with self._refused("cannot be removed"):
            self.session.write({'slip_ids': [(2, slip.id)]})
        self.session.move_id.action_post()
        self.assertFalse(self._transfers(), 'its Clear moves a cheque to the bank')

    def _new_slip(self, method, amount, ref, bank=None, category='restricted'):
        return (0, 0, {'pos_payment_method_id': method.id, 'slip_type': category, 'amount': amount,
                       'slip_no': ref, 'bank_id': (bank or self.meezan).id})

    def test_slips_added_after_closing(self):
        self.session.action_pos_session_open()
        self._order([(self.bank, 2000)], self.zakat)
        self._order([(self.cash, 1000)], self.zakat)
        bank1, cash1 = self._close_with_slips([(self.bank, 'restricted', 2000, 'B-1'),
                                               (self.cash, 'restricted', 1000, 'C-1')])
        move = self.session.move_id
        # a slip added alone: its category would no longer add up
        with self._refused('total'):
            self.session.write({'slip_ids': [self._new_slip(self.bank, 800, 'B-2')]})
        with self._refused('needs the bank'):
            self.session.write({'slip_ids': [(1, bank1.id, {'amount': 1200}),
                                             (0, 0, {'pos_payment_method_id': self.bank.id, 'slip_type': 'restricted',
                                                     'amount': 800, 'slip_no': 'B-2'})]})
        # the amount of a slip split over a new one, saved together (Edit Deposit Slips)
        self.session.write({'slip_ids': [
            (1, bank1.id, {'amount': 1200}), self._new_slip(self.bank, 800, 'B-2', self.hbl),
            (1, cash1.id, {'amount': 600}), self._new_slip(self.cash, 400, 'C-2'),
        ]})
        bank2 = self.session.slip_ids.filtered(lambda s: s.slip_no == 'B-2')
        cash2 = self.session.slip_ids.filtered(lambda s: s.slip_no == 'C-2')
        self.assertEqual((bank2.type, cash2.type), ('Zakat', 'Zakat'))
        self.assertEqual(bank2.move_line_id.move_id, move, 'a bank slip: a line of the session entry')
        self.assertEqual((bank2.move_line_id.balance, bank2.move_line_id.bank_journal_id,
                          bank2.move_line_id.account_id), (800, self.hbl, self.zakat_transit))
        self.assertEqual(move.state, 'draft')
        cash_line = cash2.move_line_id.move_id.statement_line_id
        self.assertEqual((cash_line.amount, cash_line.move_id.state), (-400, 'posted'), 'a cash slip: a cash journal line')
        self.assertEqual(sum(self.session.statement_line_ids.mapped('amount')), 0)

        move.action_post()
        self.assertEqual(sorted((t.amount, t.deposit_slip_no, t.dest_journal_id.name) for t in self._transfers()), [
            (400, 'C-2', 'JTT Meezan'), (600, 'C-1', 'JTT Meezan'), (800, 'B-2', 'JTT HBL'), (1200, 'B-1', 'JTT Meezan')])
        with self._refused('not a draft'):
            self.session.write({'slip_ids': [self._new_slip(self.bank, 100, 'B-3')]})

    def test_slips_removed_after_closing(self):
        self.session.action_pos_session_open()
        self._order([(self.bank, 2000)], self.zakat)
        self._order([(self.cash, 1000)], self.zakat)
        bank1, bank2, cash1, cash2 = self._close_with_slips([
            (self.bank, 'restricted', 1200, 'B-1'), (self.bank, 'restricted', 800, 'B-2'),
            (self.cash, 'restricted', 600, 'C-1'), (self.cash, 'restricted', 400, 'C-2')])
        bank_item, cash_line = bank2.move_line_id, cash2.move_line_id.move_id.statement_line_id
        with self._refused('total'):
            bank2.unlink()
        # two slips made one
        self.session.write({'slip_ids': [(2, bank2.id), (1, bank1.id, {'amount': 2000}),
                                         (2, cash2.id), (1, cash1.id, {'amount': 1000})]})
        self.assertFalse(bank_item.exists(), 'its line left the session entry')
        self.assertFalse(cash_line.exists(), 'its cash journal line is deleted')
        self.assertEqual(bank1.move_line_id.balance, 2000)
        self.assertEqual(cash1.move_line_id.move_id.statement_line_id.amount, -1000)
        self.session.move_id.action_post()
        self.assertEqual(sorted(self._transfers().mapped('amount')), [1000, 2000])

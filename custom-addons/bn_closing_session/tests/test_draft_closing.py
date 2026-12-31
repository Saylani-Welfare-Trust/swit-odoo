import json

from odoo.tests import TransactionCase, tagged

from odoo.addons.bn_pos_order.tests.common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestDraftClosingEntry(TransactionCase):
    """A closed session's entry stays in draft for Accounts; the matches its
    closing makes are recorded and made when Accounts post it."""

    def setUp(self):
        super().setUp()
        env = self.env
        self.config = env['pos.config'].create({'name': 'DCE Counter'})
        self.journal = env['account.journal'].search([('type', '=', 'general')], limit=1)
        self.receivable = env['account.account'].create({
            'name': 'DCE Receivable', 'code': 'DCER', 'account_type': 'asset_receivable', 'reconcile': True})
        self.income = env['account.account'].search([('account_type', '=', 'income')], limit=1)

    def _move(self, debit_account, credit_account, amount, post=True):
        move = self.env['account.move'].create({'journal_id': self.journal.id, 'line_ids': [
            (0, 0, {'account_id': debit_account.id, 'debit': amount}),
            (0, 0, {'account_id': credit_account.id, 'credit': amount})]})
        if post:
            move.action_post()
        return move

    def test_matches_made_when_posted(self):
        payment = self._move(self.income, self.receivable, 100)              # receivable credited, posted
        closing = self._move(self.receivable, self.income, 100, post=False)  # the session's entry, draft
        session = self.env['pos.session'].create({'config_id': self.config.id, 'user_id': self.env.uid})
        lines = (payment | closing).line_ids.filtered(lambda l: l.account_id == self.receivable)
        pending = []
        lines.with_context(bn_defer_reconcile=pending).reconcile()   # what the closing does
        self.assertEqual(pending, [sorted(lines.ids)])
        self.assertFalse(any(lines.mapped('reconciled')), 'nothing matched while the entry is a draft')
        session.write({'state': 'closed', 'move_id': closing.id, 'closing_reconcile_pending': json.dumps(pending)})
        closing.action_post()                                          # Accounts post it
        self.assertTrue(all(lines.mapped('reconciled')))
        # reset to draft and posted again: matched again
        closing.button_draft()
        self.assertFalse(any(lines.mapped('reconciled')))
        closing.action_post()
        self.assertTrue(all(lines.mapped('reconciled')))

    def test_reconcile_untouched_without_the_context(self):
        payment = self._move(self.income, self.receivable, 50)
        other = self._move(self.receivable, self.income, 50)
        lines = (payment | other).line_ids.filtered(lambda l: l.account_id == self.receivable)
        lines.reconcile()
        self.assertTrue(all(lines.mapped('reconciled')))


@tagged('post_install', '-at_install')
class TestCashClosingLeftInDraft(PosSessionCase):
    """Odoo posts a session's entry before matching its cash lines: the
    closing leaves it in draft all the same (its deposit slips can still be
    changed), the matches made when Accounts post it."""

    def test_cash_session_entry_left_in_draft(self):
        self.session.action_pos_session_open()
        self._order([(self.cash, 300)])
        self.session.company_id.account_default_pos_neutrnal_receivable_account_id = self.env['account.account'].create({
            'name': 'DCE Other in transit', 'code': 'DCEOT', 'account_type': 'asset_current'})
        deposit_bank = self.env['account.journal'].create({'name': 'DCE Bank', 'code': 'DCEB', 'type': 'bank'})
        lines = {str(self.cash.id): {'neutral': [{'amount': 300, 'ref': 'DCE-1', 'bank': str(deposit_bank.id)}]}}
        self.env.flush_all()
        self.assertEqual(self.session.close_session_from_ui(lines=lines, cash_counted=0), {'successful': True})
        move = self.session.move_id
        self.assertEqual(move.state, 'draft')
        self.assertTrue(self.session.closing_reconcile_pending, 'the cash matches wait for the entry')
        move.action_post()
        receivable = move.line_ids.filtered(lambda line: line.account_id.reconcile)
        self.assertTrue(receivable)
        self.assertTrue(all(receivable.mapped('reconciled')))

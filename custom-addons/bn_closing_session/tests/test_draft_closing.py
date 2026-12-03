import json

from odoo.tests import TransactionCase, tagged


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

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCreatedMoves(TransactionCase):
    """Entries the reconciliation posts for statement lines with no entry in
    Odoo are tagged with it; unreconciling or cancelling reverses a posted
    one (once) and cancels a draft one, so reconciling again leaves one live
    entry, not two."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.journal = env['account.journal'].create({'name': 'Rec Bank C', 'type': 'bank', 'code': 'RBC'})
        cls.config = env['bank.statement.config'].create({'name': 'Rec Config C', 'journal_id': cls.journal.id})
        cls.master = env['bank.reconciliation.master'].create({
            'journal_id': cls.journal.id, 'bank_statement_config_id': cls.config.id, 'opening_balance': 0})
        cls.other = env['account.account'].create({'name': 'Rec Charges', 'code': 'RECC1', 'account_type': 'expense'})

    def _move(self, post=True, tag=True, narration=None):
        move = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self.journal.id,
            'narration': narration or 'Bank Reconciliation: %s - Transaction: charges' % self.master.name,
            'bank_reconciliation_created_id': self.master.id if tag else False,
            'line_ids': [
                (0, 0, {'account_id': self.other.id, 'debit': 150, 'credit': 0}),
                (0, 0, {'account_id': self.journal.default_account_id.id, 'debit': 0, 'credit': 150})]})
        if post:
            move.action_post()
        return move

    def test_posted_entry_reversed_once(self):
        Reconciled = self.env['bank.reconciliation.reconciled']
        move = self._move()
        Reconciled._undo_created_moves(move, 'unreconciled')
        reversal = move.reversal_move_id
        self.assertEqual(len(reversal), 1)
        self.assertEqual(reversal.state, 'posted')
        self.assertIn('unreconciled', reversal.ref)
        self.assertEqual(sum((move.line_ids | reversal.line_ids).filtered(
            lambda l: l.account_id == self.other).mapped('balance')), 0, 'nothing left on the account')
        Reconciled._undo_created_moves(move, 'again')
        self.assertEqual(move.reversal_move_id, reversal, 'never reversed twice')

    def test_draft_cancelled_untagged_left_alone(self):
        Reconciled = self.env['bank.reconciliation.reconciled']
        draft, foreign = self._move(post=False), self._move(tag=False)
        Reconciled._undo_created_moves(draft | foreign, 'cancelled')
        self.assertEqual(draft.state, 'cancel')
        self.assertEqual((foreign.state, foreign.reversal_move_id), ('posted', self.env['account.move']),
                         'an entry the reconciliation did not make is never touched')

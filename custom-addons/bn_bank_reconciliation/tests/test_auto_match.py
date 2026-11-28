from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAutoMatch(TransactionCase):
    """Auto Match and Reconcile skip the transactions already reconciled (looked
    up once for the whole statement) and still process the others."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.journal = cls.env['account.journal'].create({'name': 'Rec Bank T', 'type': 'bank', 'code': 'RBT'})
        config = cls.env['bank.statement.config'].create({'name': 'Rec Config T', 'journal_id': cls.journal.id})
        cls.master = cls.env['bank.reconciliation.master'].create({
            'journal_id': cls.journal.id, 'bank_statement_config_id': config.id})
        Transaction = cls.env['bank.reconciliation.transaction']
        today = fields.Date.today()
        cls.done = Transaction.create({'master_id': cls.master.id, 'date': today, 'description': 'Done T', 'debit': 100})
        cls.open = Transaction.create({'master_id': cls.master.id, 'date': today, 'description': 'Open T', 'debit': 200})
        cls.env['bank.reconciliation.reconciled'].create({
            'master_id': cls.master.id, 'transaction_id': cls.done.id, 'date': today, 'description': 'Done T', 'debit': 100,
            'account_id': cls.journal.default_account_id.id})

    def test_auto_match_skips_reconciled(self):
        (self.done | self.open)._auto_match_transactions()
        self.assertEqual(self.done.state, 'draft', 'already reconciled: left as it is')
        self.assertEqual(self.open.state, 'unmatched', 'no journal item to match it with')

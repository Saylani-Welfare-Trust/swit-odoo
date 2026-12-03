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


@tagged('post_install', '-at_install')
class TestStatementSigns(TransactionCase):
    """On a statement Credit is money in: the Net Amount of a line and the Total
    Amount follow the Closing Balance (closing = opening + total)."""

    def test_money_in_positive(self):
        journal = self.env['account.journal'].create({'name': 'Sign Bank T', 'type': 'bank', 'code': 'SBT'})
        config = self.env['bank.statement.config'].create({'name': 'Sign Config T', 'journal_id': journal.id})
        master = self.env['bank.reconciliation.master'].create({
            'journal_id': journal.id, 'bank_statement_config_id': config.id, 'opening_balance': 1000})
        Transaction = self.env['bank.reconciliation.transaction']
        today = fields.Date.today()
        deposit = Transaction.create({'master_id': master.id, 'date': today, 'description': 'In', 'credit': 500})
        withdrawal = Transaction.create({'master_id': master.id, 'date': today, 'description': 'Out', 'debit': 200})
        self.assertEqual((deposit.amount, withdrawal.amount), (500, -200))
        self.assertEqual(master.closing_balance, 1300)
        self.assertEqual(master.total_amount, 300)
        self.assertEqual(master.opening_balance + master.total_amount, master.closing_balance)
        # an amount given alone: positive is money in
        given = Transaction.create({'master_id': master.id, 'date': today, 'description': 'Given', 'amount': 50})
        self.assertEqual((given.credit, given.debit), (50, 0))

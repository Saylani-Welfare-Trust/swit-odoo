from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMultiMatchCreate(TransactionCase):
    """Match Several Statement Lines, new entry: a line the bank shows with no
    entry in Odoo (bank charges, profit) is booked the way the money went,
    and the reconciliation can then be completed."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.journal = env['account.journal'].create({'name': 'Rec Bank M', 'type': 'bank', 'code': 'RBM'})
        config = env['bank.statement.config'].create({'name': 'Rec Config M', 'journal_id': cls.journal.id})
        cls.master = env['bank.reconciliation.master'].create({
            'journal_id': cls.journal.id, 'bank_statement_config_id': config.id, 'state': 'uploaded'})
        cls.bank = cls.journal.default_account_id
        cls.charges = env['account.account'].create({'name': 'Rec Charges M', 'code': 'RECM1', 'account_type': 'expense'})
        cls.profit = env['account.account'].create({'name': 'Rec Profit M', 'code': 'RECM2', 'account_type': 'income'})

    def _line(self, description, **amounts):
        return self.env['bank.reconciliation.transaction'].create(dict(
            master_id=self.master.id, date=fields.Date.today(), description=description, **amounts))

    def _match(self, lines, account):
        wizard = self.env['reconcile.multi.match.wizard'].create({
            'master_id': self.master.id, 'transaction_ids': [(6, 0, lines.ids)],
            'match_mode': 'create', 'account_id': account.id, 'label': 'New entry'})
        preview = wizard.entry_preview
        wizard.action_match()
        move = lines.matched_move_id
        self.assertEqual(len(move), 1)
        balances = {}
        for line in move.line_ids:
            balances[line.account_id] = balances.get(line.account_id, 0) + line.balance
        return preview, balances

    def test_money_out_debits_the_account(self):
        lines = self._line('Charge 1', debit=150) | self._line('Charge 2', debit=100)
        preview, balances = self._match(lines, self.charges)
        self.assertEqual(balances, {self.charges: 250, self.bank: -250}, 'money out: the bank is credited')
        self.assertTrue(preview.startswith('Debit  %s' % self.charges.display_name))
        self.assertEqual(set(lines.mapped('state')), {'reconciled'})
        self.master.action_validate_reconciliation()
        self.assertEqual(self.master.state, 'completed')
        self.assertEqual(lines.matched_move_id.state, 'posted')

    def test_money_in_credits_the_account(self):
        lines = self._line('Profit', credit=80)
        preview, balances = self._match(lines, self.profit)
        self.assertEqual(balances, {self.profit: -80, self.bank: 80}, 'money in: the bank is debited')
        self.assertTrue(preview.startswith('Debit  %s' % self.bank.display_name))
        self.master.action_validate_reconciliation()
        self.assertEqual(self.master.state, 'completed')

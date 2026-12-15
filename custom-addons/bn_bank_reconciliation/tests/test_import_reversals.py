import base64

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestImportReversals(TransactionCase):
    """Negative amounts of a statement: a reversal is left out with the row it
    reverses, so the totals are the bank's."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.journal = cls.env['account.journal'].create({'name': 'Rec Bank R', 'type': 'bank', 'code': 'RBR'})
        HeaderType = cls.env['bank.statement.header.type']
        cls.config = cls.env['bank.statement.config'].create({
            'name': 'Rec Config R', 'journal_id': cls.journal.id,
            'bank_statement_header_line_ids': [
                (0, 0, {
                    'header_type_id': (HeaderType.search([('name', '=', name)], limit=1)
                                       or HeaderType.create({'name': name})).id,
                    'position': position,
                })
                for position, name in enumerate(('Date', 'Description', 'Debit', 'Credit'))
            ],
        })

    def _import(self, *lines):
        master = self.env['bank.reconciliation.master'].create({
            'journal_id': self.journal.id, 'bank_statement_config_id': self.config.id, 'opening_balance': 1000})
        content = '\n'.join(('Date,Description,Debit,Credit,Branch,Cheque,Account',) + lines)
        self.env['import.bank.statement.wizard'].create({
            'master_id': master.id, 'file_name': 'statement.csv', 'file': base64.b64encode(content.encode()),
        }).action_import()
        return master

    def _descriptions(self, master):
        return sorted(master.transaction_ids.mapped('description'))

    def test_reversal_left_out_with_its_original(self):
        master = self._import(
            '01-10-2026,Other same amount,0,500,132,11112222,660002',
            '01-10-2026,Bounced,0,500,132,33334444,660002',
            '01-10-2026,Same slip other amount,0,700,132,33334444,660002',
            '02-10-2026,Reversal,0,-500,132,33334444,660002',
            '03-10-2026,Deposited again,0,500,132,33334444,660002',
            '03-10-2026,Withdrawal,200,0,132,,660002',
            '03-10-2026,Deposit,0,50,132,,660002',
        )
        self.assertEqual(self._descriptions(master), [
            'Deposit', 'Deposited again', 'Other same amount', 'Same slip other amount', 'Withdrawal'])
        self.assertEqual(master.total_debit, 200)
        self.assertEqual(master.total_credit, 1750, 'the sum of the Credit column')
        self.assertEqual(master.closing_balance, 2550, 'opening - debit + credit')
        self.assertTrue(master.message_ids.filtered(lambda m: 'reverses row 3' in m.body))

    def test_newest_first(self):
        master = self._import(
            '03-10-2026,Deposited again,0,500,132,33334444,',
            '02-10-2026,Reversal,0,-500,132,33334444,',
            '01-10-2026,Bounced,0,500,132,33334444,',
        )
        self.assertEqual(self._descriptions(master), ['Deposited again'])

    def test_original_not_in_file(self):
        # Same amount and branch, but nothing says it is the reversed cheque
        master = self._import(
            '01-10-2026,Other same amount,0,500,132,11112222,',
            '02-10-2026,Reversal,0,-500,132,33334444,',
            '02-10-2026,Deposit,0,300,132,,',
        )
        reversal = master.transaction_ids.filtered(lambda t: t.description == 'Reversal')
        self.assertEqual((reversal.debit, reversal.credit), (500, 0))
        self.assertEqual((master.total_debit, master.total_credit), (500, 800))
        self.assertEqual(master.closing_balance, 1300)

    def test_bank_writing_a_column_as_negative(self):
        master = self._import(
            '01-10-2026,Withdrawal,"-1,200.00",0,132,,',
            '02-10-2026,Withdrawal 2,(300.00),0,132,,',
            '02-10-2026,Withdrawal 3,10.00-,0,132,,',
            '02-10-2026,Deposit,0,900,132,,',
        )
        self.assertEqual(len(master.transaction_ids), 4)
        self.assertEqual((master.total_debit, master.total_credit), (1510, 900))

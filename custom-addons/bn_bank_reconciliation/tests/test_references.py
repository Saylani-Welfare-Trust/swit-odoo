import base64

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestReferenceMatch(TransactionCase):
    """A statement line has a Reference Number and Reference 1 to 4: any one of
    them found in the Reference of an entry is a reference match."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.journal = env['account.journal'].create({'name': 'Rec Bank F', 'type': 'bank', 'code': 'RBF'})
        cls.config = env['bank.statement.config'].create({'name': 'Rec Config F', 'journal_id': cls.journal.id})
        cls.master = env['bank.reconciliation.master'].create({
            'journal_id': cls.journal.id, 'bank_statement_config_id': cls.config.id})
        cls.income = env['account.account'].create({'name': 'Rec Donations F', 'code': 'RECF1', 'account_type': 'income'})
        cls.today = fields.Date.today()

    def _entry(self, ref, amount=500):
        move = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self.journal.id, 'date': self.today, 'ref': ref,
            'line_ids': [
                (0, 0, {'name': 'Bank', 'account_id': self.journal.default_account_id.id, 'debit': amount}),
                (0, 0, {'name': 'Donation', 'account_id': self.income.id, 'credit': amount})]})
        move.action_post()
        return move

    def _line(self, **references):
        return self.env['bank.reconciliation.transaction'].create(dict(
            master_id=self.master.id, date=self.today, description='Cash deposit', credit=500, **references))

    def test_any_reference_matches(self):
        for field_name in ('reference_1', 'reference_2', 'reference_3', 'reference_4'):
            with self.subTest(field_name=field_name):
                move = self._entry('IBFT 778899 %s' % field_name)
                line = self._line(reference='TRX-%s' % field_name, **{field_name: '778899 %s' % field_name.upper()})
                line._auto_match_transactions()
                self.assertEqual(line.matched_move_id, move)
                self.assertTrue(line.matched_by_reference)
                self.assertEqual((line.match_score, line.confidence_level), (50, 'medium'),
                                 'amount 30 + reference 20')

    def test_no_reference_found(self):
        self._entry('IBFT 112233')
        line = self._line(reference_1='445566', reference_2='  ', reference_4='778800')
        line._auto_match_transactions()
        self.assertEqual(line.state, 'matched', 'still matched on the amount')
        self.assertFalse(line.matched_by_reference)
        self.assertEqual(line.match_score, 30)

    def test_entry_without_reference(self):
        self._entry(False)
        line = self._line(reference_1='445566')
        line._auto_match_transactions()
        self.assertFalse(line.matched_by_reference)

    def test_reference_picks_the_entry(self):
        """Two entries of the same amount: the one holding a reference wins"""
        self._entry('IBFT 100001')
        wanted = self._entry('IBFT 100002')
        line = self._line(reference_3='100002')
        line._auto_match_transactions()
        self.assertEqual(line.matched_move_id, wanted)


@tagged('post_install', '-at_install')
class TestReferenceImport(TransactionCase):
    """The Reference 1 to 4 header types exist after install and their columns
    fill the lines' Reference 1 to 4 on import."""

    def test_import_fills_references(self):
        HeaderType = self.env['bank.statement.header.type']
        names = ('Date', 'Description', 'Debit', 'Credit', 'Reference',
                 'Reference 1', 'Reference 2', 'Reference 3', 'Reference 4')
        for name in names[5:]:
            self.assertEqual(HeaderType.search_count([('name', '=', name)]), 1, '%s created once' % name)
        journal = self.env['account.journal'].create({'name': 'Rec Bank G', 'type': 'bank', 'code': 'RBG'})
        config = self.env['bank.statement.config'].create({
            'name': 'Rec Config G', 'journal_id': journal.id,
            'bank_statement_header_line_ids': [
                (0, 0, {
                    'header_type_id': (HeaderType.search([('name', '=', name)], limit=1)
                                       or HeaderType.create({'name': name})).id,
                    'position': position,
                })
                for position, name in enumerate(names)
            ],
        })
        master = self.env['bank.reconciliation.master'].create({
            'journal_id': journal.id, 'bank_statement_config_id': config.id})
        content = '\n'.join((
            'Date,Description,Debit,Credit,Ref,Ref 1,Ref 2,Ref 3,Ref 4',
            '2026-12-01,Deposit,,500,TRX1,CHQ 1001, 2002 ,,IBFT 4004',
        ))
        self.env['import.bank.statement.wizard'].create({
            'master_id': master.id, 'file_name': 'statement.csv', 'file': base64.b64encode(content.encode()),
        }).action_import()
        line = master.transaction_ids
        self.assertEqual(
            (line.reference, line.reference_1, line.reference_2, line.reference_3, line.reference_4),
            ('TRX1', 'CHQ 1001', '2002', False, 'IBFT 4004'))

    def test_missing_types_not_doubled(self):
        HeaderType = self.env['bank.statement.header.type']
        HeaderType._create_missing_types(['Reference 1', 'Rec Extra Type'])
        self.assertEqual(HeaderType.search_count([('name', '=', 'Reference 1')]), 1)
        self.assertEqual(HeaderType.search_count([('name', '=', 'Rec Extra Type')]), 1)

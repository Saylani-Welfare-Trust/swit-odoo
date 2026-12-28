from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMatchPoints(TransactionCase):
    """The points of each match option and the High / Medium Match scores are set
    on the reconciliation; a matched line keeps what each option gave and why."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.journal = env['account.journal'].create({'name': 'Rec Bank P', 'type': 'bank', 'code': 'RBP'})
        cls.config = env['bank.statement.config'].create({'name': 'Rec Config P', 'journal_id': cls.journal.id})
        cls.income = env['account.account'].create({'name': 'Rec Donations P', 'code': 'RECP1', 'account_type': 'income'})
        cls.today = fields.Date.today()

    def setUp(self):
        super().setUp()
        self.master = self.env['bank.reconciliation.master'].create({
            'journal_id': self.journal.id, 'bank_statement_config_id': self.config.id})

    def _entry(self, ref='IBFT 778899', payment_reference=False, amount=500):
        move = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self.journal.id, 'date': self.today, 'ref': ref,
            'payment_reference': payment_reference,
            'line_ids': [
                (0, 0, {'name': 'Bank', 'account_id': self.journal.default_account_id.id, 'debit': amount}),
                (0, 0, {'name': 'Donation', 'account_id': self.income.id, 'credit': amount})]})
        move.action_post()
        return move

    def _match(self, **values):
        line = self.env['bank.reconciliation.transaction'].create(dict(dict(
            master_id=self.master.id, date=self.today, description='Cash deposit', credit=500,
            reference_1='778899'), **values))
        line._auto_match_transactions()
        return line

    def test_default_points(self):
        self._entry()
        line = self._match()
        self.assertEqual((line.match_score, line.confidence_level), (50, 'medium'), 'amount 30 + reference 20')
        self.assertIn('Score 50: Medium Match', line.match_details)
        self.assertIn('778899 found in the entry Reference', line.match_details)
        self.assertIn('The statement line has no partner', line.match_details)

    def test_points_set_by_hand(self):
        self._entry()
        self.master.write({'points_amount': 50, 'points_reference': 40})
        line = self._match()
        self.assertEqual((line.match_score, line.confidence_level), (90, 'high'))
        self.assertIn('+40', line.match_details)

    def test_scores_set_by_hand(self):
        self._entry()
        self.master.write({'high_match_score': 50, 'medium_match_score': 20})
        line = self._match()
        self.assertEqual((line.match_score, line.confidence_level), (50, 'high'))
        self.master.write({'high_match_score': 90, 'medium_match_score': 80})
        self.assertEqual(self.master._get_confidence_level(50), 'low')

    def test_two_options_ticked(self):
        """Only Amount and Date ticked: 35 at best, every matched line a Low Match"""
        self._entry(payment_reference='PAY-1')
        self.master.write({
            'match_by_reference': False, 'match_by_partner': False, 'match_by_invoice': False,
            'match_by_payment_reference': False, 'match_by_description': False, 'match_by_date': True,
        })
        self.assertEqual(self.master.max_match_score, 35)
        self.assertIn('every matched line will be a Low Match', self.master.match_score_warning)
        line = self._match(payment_reference='PAY-1')
        self.assertEqual((line.match_score, line.confidence_level), (35, 'low'))
        self.assertFalse(line.matched_by_reference, 'not ticked: not counted')
        self.assertIn('Not ticked (would match)', line.match_details)

    def test_warning_when_high_is_out_of_reach(self):
        self.master.write({'match_by_partner': False, 'match_by_invoice': False, 'match_by_reference': False})
        # amount 30 + payment reference 10 + description 5
        self.assertEqual(self.master.max_match_score, 45)
        self.assertIn('no line can be a High Match', self.master.match_score_warning)
        self.master.match_by_reference = True
        self.assertFalse(self.master.match_score_warning)

    def test_payment_reference_tick(self):
        self._entry(payment_reference='PAY-778')
        line = self._match(payment_reference='PAY-778')
        self.assertEqual(line.match_score, 60, 'amount 30 + reference 20 + payment reference 10')
        self.assertEqual(line.confidence_level, 'high')

    def test_nothing_to_compare(self):
        line = self._match()
        self.assertEqual(line.state, 'unmatched')
        self.assertIn('Nothing to compare', line.match_details)
        self.assertIn('money in', line.match_details)

    def test_compared_but_no_option_matched(self):
        self._entry(ref='OTHER')
        self.master.write({'match_by_amount': False, 'match_by_description': False})
        line = self._match(credit=999)
        self.assertEqual(line.state, 'unmatched')
        self.assertIn('none matched a ticked option', line.match_details)

    def test_manual_match_and_reject(self):
        move = self._entry(ref='NOT THE SAME')
        line = self.env['bank.reconciliation.transaction'].create({
            'master_id': self.master.id, 'date': self.today, 'description': 'Cash deposit', 'credit': 500})
        item = move.line_ids.filtered(lambda l: l.account_id == self.journal.default_account_id)
        line._apply_match({'move_line': item, 'move': move}, manual=True)
        self.assertEqual((line.match_score, line.confidence_level), (100, 'high'))
        self.assertIn('Matched by hand', line.match_details)
        self.assertIn('would score 30', line.match_details)
        line.action_reject_match()
        self.assertFalse(line.match_details)

    def test_wrong_points_refused(self):
        with self.assertRaises(ValidationError):
            self.master.points_partner = -5
        with self.assertRaises(ValidationError):
            self.master.write({'high_match_score': 30, 'medium_match_score': 40})

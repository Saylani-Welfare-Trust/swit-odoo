from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestApprovalConstraint(TransactionCase):
    """A transfer whose rule needs approval cannot be posted without a Shariah
    Law Person and member approval. The check is on stored fields: Odoo does not
    run a constraint on 'Requires Approval' (not stored)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        plan = cls.env['account.analytic.plan'].search([('name', '=', 'Segment')], limit=1) \
            or cls.env['account.analytic.plan'].create({'name': 'Segment'})
        Account = cls.env['account.analytic.account']
        cls.source = Account.create({'name': 'SL T Zakat', 'plan_id': plan.id})
        cls.dest = Account.create({'name': 'SL T Welfare', 'plan_id': plan.id})
        cls.env['segment.transfer.rule'].create({
            'source_segment_id': cls.source.id, 'destination_segment_ids': [(6, 0, cls.dest.ids)],
            'allowed': True, 'requires_approval': True})

    def _transfer(self):
        return self.env['shariah.transfer'].create({
            'source_analytic_account_id': self.source.id, 'destination_analytic_account_id': self.dest.id,
            'amount': 100})

    def test_posting_without_approval_is_refused(self):
        transfer = self._transfer()
        self.assertTrue(transfer.requires_approval)
        with self.assertRaisesRegex(ValidationError, 'Shariah Law Person'):
            transfer.write({'state': 'posted'})

    def test_draft_without_approval_is_fine(self):
        transfer = self._transfer()
        transfer.write({'note': 'still a draft', 'amount': 150})
        self.assertEqual(transfer.state, 'draft')

    def test_post_asks_for_member_approval(self):
        transfer = self._transfer()
        transfer.action_post()
        self.assertEqual(transfer.state, 'member_approval')

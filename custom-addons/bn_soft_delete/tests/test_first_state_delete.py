from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

UI = 'odoo.addons.bn_soft_delete.models.base._ui_call'


@tagged('post_install', '-at_install')
class TestFirstStateDelete(TransactionCase):
    """A document is deleted from the screens only in its first state, by the
    users who may create it; its lines only while it is in its first state."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if 'material.request' not in cls.env:
            cls.skipTest(cls, 'needs a BytesNode document (Material Request)')
        ref = cls.env.ref
        cls.product = cls.env['product.product'].create({'name': 'FSD Paper', 'detailed_type': 'consu'})
        cls.requester = cls.env['res.users'].create({
            'name': 'FSD Requester', 'login': 'fsd_requester', 'all_nodes': True,
            'allowed_product_category_ids': [(6, 0, cls.env['product.category'].search([]).ids)],
            'groups_id': [(6, 0, [ref('base.group_user').id, ref('bn_material_request.menu_group_user').id])]})
        cls.auditor = cls.env['res.users'].create({
            'name': 'FSD Auditor', 'login': 'fsd_auditor', 'all_nodes': True,
            'groups_id': [(6, 0, [ref('base.group_user').id,
                                  ref('bn_material_request.material_request_audit_group').id])]})

    def _request(self):
        return self.env['material.request'].with_user(self.requester).create({
            'line_ids': [(0, 0, {'product_id': self.product.id, 'quantity': 2})]})

    def test_rule_applies_to_documents_and_lines(self):
        Request = self.env['material.request']
        self.assertEqual(Request._bn_first_state(), ('state', 'draft'))
        self.assertEqual(self.env['material.request.line']._bn_parent_links(), ['approval_id'])
        self.assertEqual(self.env['res.partner']._bn_first_state(), (None, None), 'Odoo models: unchanged')

    def test_creator_deletes_a_draft(self):
        request = self._request()
        self.assertTrue(request.with_user(self.requester).check_access_rights('unlink', raise_exception=False))
        with patch(UI, return_value=('unlink', 'material.request')):
            request.with_user(self.requester).unlink()
        self.assertFalse(request.exists())

    def test_not_in_first_state_refused(self):
        request = self._request()
        request.sudo().state = 'hod_approval'
        with patch(UI, return_value=('unlink', 'material.request')), self.assertRaises(UserError):
            request.with_user(self.requester).unlink()
        self.assertTrue(request.exists())

    def test_who_cannot_create_cannot_delete(self):
        portal = self.env['res.users'].create({
            'name': 'FSD Portal', 'login': 'fsd_portal',
            'groups_id': [(6, 0, [self.env.ref('base.group_portal').id])]})
        Request = self.env['material.request']
        self.assertFalse(Request.with_user(portal).check_access_rights('create', raise_exception=False))
        self.assertFalse(Request.with_user(portal).check_access_rights('unlink', raise_exception=False))
        self.assertTrue(Request.with_user(self.requester).check_access_rights('unlink', raise_exception=False))

    def test_lines_removed_only_in_first_state(self):
        request = self._request()
        line = request.line_ids
        with patch(UI, return_value=('web_save', 'material.request')):
            request.with_user(self.requester).write({'line_ids': [(2, line.id)]})
        self.assertFalse(line.exists(), 'in Draft: removed')
        request.with_user(self.requester).write({'line_ids': [(0, 0, {'product_id': self.product.id, 'quantity': 1})]})
        request.sudo().state = 'hod_approval'
        with patch(UI, return_value=('web_save', 'material.request')), self.assertRaises(UserError):
            request.with_user(self.requester).write({'line_ids': [(2, request.line_ids.id)]})
        with patch(UI, return_value=('unlink', 'material.request.line')), self.assertRaises(UserError):
            request.line_ids.with_user(self.requester).unlink()

    def test_programs_not_affected(self):
        """What the programs delete themselves (not a screen delete) goes through."""
        request = self._request()
        request.sudo().state = 'hod_approval'
        request.line_ids.sudo().unlink()
        self.assertFalse(request.line_ids)

    def test_line_with_own_status_follows_its_document(self):
        """A Draft line of an approved application is not deleted."""
        if 'welfare' not in self.env:
            self.skipTest('needs Welfare')
        Line = self.env['welfare.line']
        self.assertIn('welfare_id', Line._bn_parent_links())
        donee = self.env['res.partner'].create({'name': 'FSD Donee'})
        welfare = self.env['welfare'].create({'donee_id': donee.id, 'order_type': 'one_time'})
        product = self.env['product.product'].create({'name': 'FSD Aid', 'type': 'service', 'list_price': 10})
        product.product_tmpl_id.is_welfare = True
        line = Line.create({
            'welfare_id': welfare.id, 'product_id': product.id, 'quantity': 1, 'amount': 10,
            'disbursement_category_id': self.env.ref('bn_welfare.disbursement_category_Cash').id,
            'collection_point': 'branch'})
        welfare.state = 'approve'
        self.assertEqual(line.state, 'draft')
        with patch(UI, return_value=('unlink', 'welfare.line')), self.assertRaises(UserError):
            line.with_user(self.requester).unlink()
        self.assertTrue(line.exists())

    def test_bank_reconciliation_draft_deleted(self):
        """A Draft bank reconciliation with nothing reconciled is deleted; once
        uploaded it is not."""
        if 'bank.reconciliation.master' not in self.env:
            self.skipTest('needs Bank Reconciliation')
        journal = self.env['account.journal'].create({'name': 'FSD Bank', 'type': 'bank', 'code': 'FSDB'})
        config = self.env['bank.statement.config'].create({'name': 'FSD Config', 'journal_id': journal.id})
        Master = self.env['bank.reconciliation.master']
        draft = Master.create({'name': 'FSD Draft', 'journal_id': journal.id, 'bank_statement_config_id': config.id})
        draft.unlink()
        self.assertFalse(draft.exists())
        uploaded = Master.create({'name': 'FSD Uploaded', 'journal_id': journal.id,
                                  'bank_statement_config_id': config.id, 'state': 'uploaded'})
        with self.assertRaises(UserError):
            uploaded.unlink()

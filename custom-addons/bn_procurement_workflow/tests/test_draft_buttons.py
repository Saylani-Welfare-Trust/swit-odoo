from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged
from odoo.tools.safe_eval import safe_eval


class _Names(dict):
    def __missing__(self, key):
        return False


def visible_buttons(record, user):
    """Names of the header buttons the user sees on the record's form (groups
    and invisible applied, as the web client does)."""
    record = record.with_user(user)
    arch = record.get_views([(False, 'form')])['views']['form']['arch']
    from lxml import etree
    header = etree.fromstring(arch).find('.//header')
    names = _Names()
    for name, field in record._fields.items():
        value = record.sudo()[name]
        names[name] = value.id if field.type == 'many2one' else (
            value.ids if field.type in ('one2many', 'many2many') else value)
    names.update({'context': {}, 'uid': user.id, 'parent': _Names()})
    # the per-user computed flags, as the user sees them
    for flag in ('is_current_user_hod', 'is_cxo_approver_allowed'):
        if flag in record._fields:
            names[flag] = record[flag]
    return {button.get('name') for button in header.iter('button')
            if not (button.get('invisible') and safe_eval(button.get('invisible'), names))}


@tagged('post_install', '-at_install')
class TestDraftButtons(TransactionCase):
    """A document in Draft shows its next step to who takes it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.requester = cls.env['res.users'].create({
            'name': 'Draft Requester', 'login': 'draft_requester',
            'groups_id': [(6, 0, [ref('base.group_user').id])]})
        cls.hod = cls.env['res.users'].create({
            'name': 'Draft HOD', 'login': 'draft_hod', 'groups_id': [(6, 0, [ref('base.group_user').id])]})
        hod_employee = cls.env['hr.employee'].create({'name': 'Draft HOD', 'user_id': cls.hod.id})
        cls.department = cls.env['hr.department'].create({'name': 'Draft Dept', 'manager_id': hod_employee.id})
        cls.env['hr.employee'].create({'name': 'Draft Requester', 'user_id': cls.requester.id,
                                       'department_id': cls.department.id})
        cls.purchaser = cls.env['res.users'].create({
            'name': 'Draft Purchaser', 'login': 'draft_purchaser',
            'groups_id': [(6, 0, [ref('base.group_user').id, ref('purchase.group_purchase_user').id,
                                  ref('bn_procurement_workflow.group_procurement_manager').id,
                                  ref('bn_purchase_customization.purchase_cxo_group').id])]})
        # every Branch / Site: the Branch / Site rule is not what is tested here
        (cls.requester | cls.hod | cls.purchaser).write({'all_nodes': True})
        cls.product = cls.env['product.product'].create({'name': 'Draft Pen', 'detailed_type': 'consu'})

    def _request(self, **vals):
        return self.env['material.request'].create(dict({
            'user_id': self.requester.id,
            'line_ids': [(0, 0, {'product_id': self.product.id, 'quantity': 1})]}, **vals))

    def test_material_request_draft_requester(self):
        """The requester has no Material Request "User" group: the form still
        shows Confirm in Draft (it showed no button at all)."""
        request = self._request()
        self.assertIn('action_check_budget', visible_buttons(request, self.requester))

    def test_material_request_hod_step(self):
        request = self._request()
        request.sudo().state = 'hod_approval'
        hod_buttons = visible_buttons(request, self.hod)
        self.assertTrue({'action_hod_approve', 'action_reject', 'action_open_revert_wizard'} <= hod_buttons)
        requester_buttons = visible_buttons(request, self.requester)
        self.assertFalse({'action_hod_approve', 'action_reject'} & requester_buttons)
        # nor over RPC: only the HOD rejects at this step
        request.sudo().rejection_reason = 'no'
        with self.assertRaises(AccessError):
            request.with_user(self.requester).action_reject()
        request.with_user(self.hod).action_reject()
        self.assertEqual(request.state, 'rejected')
        self.assertIn('action_reset_to_draft', visible_buttons(request, self.requester))

    def test_purchase_request_draft(self):
        """A request made for Material Requests is approved by the Procurement
        Manager from Draft (it has no Confirm step); one entered by hand is
        confirmed first."""
        request = self._request()
        # an approved request short of its product
        self.env.cr.execute("UPDATE material_request SET state = 'pending', has_shortage = TRUE WHERE id = %s",
                            (request.id,))
        request.invalidate_recordset(['state', 'has_shortage'])
        requisition = self.env['purchase.requisition'].create({
            'material_request_ids': [(6, 0, request.ids)],
            'line_ids': [(0, 0, {'product_id': self.product.id, 'product_qty': 1})]})
        self.assertIn('action_procurement_approve', visible_buttons(requisition, self.purchaser))
        by_hand = self.env['purchase.requisition'].create({
            'line_ids': [(0, 0, {'product_id': self.product.id, 'product_qty': 1})]})
        self.assertNotIn('action_procurement_approve', visible_buttons(by_hand, self.purchaser))
        by_hand.state = 'confirm'
        self.assertIn('action_procurement_approve', visible_buttons(by_hand, self.purchaser))

    def test_rfq_entered_by_hand(self):
        """An RFQ with no Purchase Request and no assigned approver: a CXO sees
        CXO Approval (it had no button to move on)."""
        vendor = self.env['res.partner'].create({'name': 'Draft Vendor'})
        rfq = self.env['purchase.order'].create({
            'partner_id': vendor.id,
            'order_line': [(0, 0, {'product_id': self.product.id, 'product_qty': 1, 'price_unit': 5})]})
        self.assertIn('action_cxo_approve_po', visible_buttons(rfq, self.purchaser))
        rfq.with_user(self.purchaser).action_cxo_approve_po()
        self.assertTrue(rfq.cxo_approved)

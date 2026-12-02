from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestClosedRequestSelection(TransactionCase):
    """Bulk Price Entry selects the quotes of a closed Purchase Request, as it
    does those of an open one, instead of trying to confirm them without their
    approvals. The request stays closed."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.write({'groups_id': [(4, cls.env.ref(group).id) for group in (
            'purchase.group_purchase_user',
            'bn_procurement_workflow.group_rfq_selection',
            'bn_purchase_customization.purchase_cxo_group',
            'bn_purchase_customization.purchase_hod_group',
        )]})
        cls.product = cls.env['product.product'].create({'name': 'Closed PR Rice', 'detailed_type': 'consu'})
        cls.vendor_a = cls.env['res.partner'].create({'name': 'Closed PR Vendor A'})
        cls.vendor_b = cls.env['res.partner'].create({'name': 'Closed PR Vendor B'})
        employee = cls.env['hr.employee'].create({'name': 'Closed PR CXO', 'user_id': cls.env.user.id})
        cls.approver = cls.env['master.cxo.approver'].create({'employee_id': employee.id})

    def _request(self, state):
        request = self.env['purchase.requisition'].create({
            'line_ids': [(0, 0, {'product_id': self.product.id, 'product_qty': 10})]})
        rfqs = self.env['purchase.order']
        for vendor in self.vendor_a, self.vendor_b:
            rfqs |= self.env['purchase.order'].create({
                'partner_id': vendor.id, 'requisition_id': request.id,
                'order_line': [(0, 0, {'product_id': self.product.id, 'product_qty': 10, 'price_unit': 1})]})
        request.line_ids._lock_quantity(10, rfqs)
        request.state = state
        return request, rfqs[0], rfqs[1]

    def _select(self, rfq, rfqs):
        wizard = self.env['rfq.price.wizard'].with_context(
            active_model='purchase.order', active_ids=rfqs.ids).create({
                'remarks': 'Selected', 'designated_cxo_approver_id': self.approver.id})
        wizard.rfq_line_ids.filtered(lambda line: line.rfq_id == rfq).select_for_confirm = True
        wizard.action_confirm_selected()

    def test_quote_selected_not_confirmed(self):
        request, rfq_a, rfq_b = self._request('done')
        self.assertTrue(rfq_a.awaiting_quote_selection)
        self._select(rfq_a, rfq_a | rfq_b)

        self.assertTrue(rfq_a.is_selected_quote)
        self.assertEqual(rfq_a.state, 'draft')
        self.assertEqual(rfq_a.designated_cxo_approver_id, self.approver)
        self.assertFalse(rfq_a.awaiting_quote_selection)
        self.assertEqual(rfq_b.state, 'cancel', "competing quote")
        self.assertEqual(request.state, 'done')
        self.assertFalse(request.selected_rfq_id)

    def test_approvals_still_required(self):
        request, rfq_a, rfq_b = self._request('done')
        with self.assertRaises(UserError):
            rfq_a.action_cxo_approve_po()  # not selected yet
        self._select(rfq_a, rfq_a | rfq_b)
        with self.assertRaises(UserError):
            rfq_a.button_confirm()

        rfq_a.action_cxo_approve_po()
        with self.assertRaises(UserError):
            rfq_a.button_confirm()
        rfq_a.action_hod_approve_po()  # within budget: CFO approval, then the Purchase Order
        self.assertTrue(rfq_a.cfo_approved)
        self.assertIn(rfq_a.state, ('purchase', 'done'))
        self.assertEqual(request.state, 'done')

    def test_request_keeps_its_earlier_selected_rfq(self):
        request, rfq_a, rfq_b = self._request('done')
        earlier = self.env['purchase.order'].create({
            'partner_id': self.vendor_a.id, 'requisition_id': request.id, 'is_selected_quote': True})
        request.selected_rfq_id = earlier
        self._select(rfq_a, rfq_a | rfq_b)
        self.assertEqual(request.selected_rfq_id, earlier)
        rfq_a.action_cxo_approve_po()
        rfq_a.action_hod_approve_po()
        self.assertIn(rfq_a.state, ('purchase', 'done'))
        self.assertEqual(request.state, 'done')

    def test_open_request_unchanged(self):
        request, rfq_a, rfq_b = self._request('rfq_sent')
        self._select(rfq_a, rfq_a | rfq_b)
        self.assertEqual(request.selected_rfq_id, rfq_a)
        self.assertEqual(request.state, 'vendor_selected')
        self.assertEqual(rfq_b.state, 'cancel')

    def test_not_selecting(self):
        self.assertFalse(self._request('cancel')[0]._is_selecting_rfqs())
        blanket = self._request('done')[0]
        blanket.write({
            'vendor_id': self.vendor_a.id,
            'type_id': self.env['purchase.requisition.type'].create({
                'name': 'Blanket', 'quantity_copy': 'none', 'is_blanket_order': True}).id})
        self.assertFalse(blanket._is_selecting_rfqs())

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestSecondBatchCxo(TransactionCase):
    """A second batch of RFQs on the same Purchase Request, selected in Bulk
    Price Entry with its own CXO approver, leaves the RFQs selected in the
    first batch - and their CXO approver - as they were."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.write({'groups_id': [(4, cls.env.ref(group).id) for group in (
            'purchase.group_purchase_user',
            'bn_procurement_workflow.group_rfq_selection',
            'bn_purchase_customization.purchase_cxo_group',
            'bn_purchase_customization.purchase_hod_group',
        )]})
        Product = cls.env['product.product']
        cls.rice = Product.create({'name': 'Batch Rice', 'detailed_type': 'consu'})
        cls.oil = Product.create({'name': 'Batch Oil', 'detailed_type': 'consu'})
        cls.vendor_a = cls.env['res.partner'].create({'name': 'Batch Vendor A'})
        cls.vendor_b = cls.env['res.partner'].create({'name': 'Batch Vendor B'})
        other_user = cls.env['res.users'].create({'name': 'Batch CXO Two', 'login': 'batch_cxo_two'})
        cls.cxo_1, cls.cxo_2 = (
            cls.env['master.cxo.approver'].create({
                'employee_id': cls.env['hr.employee'].create({'name': name, 'user_id': user.id}).id})
            for name, user in (('Batch CXO One', cls.env.user), ('Batch CXO Two', other_user)))
        cls.request = cls.env['purchase.requisition'].create({'line_ids': [
            (0, 0, {'product_id': cls.rice.id, 'product_qty': 10}),
            (0, 0, {'product_id': cls.oil.id, 'product_qty': 5}),
        ]})
        cls.request.state = 'rfq_sent'

    def _rfqs(self, product, qty):
        rfqs = self.env['purchase.order']
        for vendor in self.vendor_a, self.vendor_b:
            rfqs |= self.env['purchase.order'].create({
                'partner_id': vendor.id, 'requisition_id': self.request.id,
                'order_line': [(0, 0, {'product_id': product.id, 'product_qty': qty, 'price_unit': 1})]})
        self.request.line_ids.filtered(lambda line: line.product_id == product)._lock_quantity(qty, rfqs)
        return rfqs

    def _wizard(self, shown, approver):
        return self.env['rfq.price.wizard'].with_context(
            active_model='purchase.order', active_ids=shown.ids).create({
                'remarks': 'Selected', 'designated_cxo_approver_id': approver.id})

    def _select(self, wizard, chosen):
        wizard.rfq_line_ids.filtered(lambda line: line.rfq_id in chosen).select_for_confirm = True
        wizard.action_confirm_selected()

    def _first_batch(self):
        rice_a, rice_b = self._rfqs(self.rice, 10)
        self._select(self._wizard(rice_a | rice_b, self.cxo_1), rice_a)
        self.assertEqual(rice_a.designated_cxo_approver_id, self.cxo_1)
        return rice_a

    def test_second_batch_keeps_first_cxo(self):
        rice_a = self._first_batch()
        oil_a, oil_b = self._rfqs(self.oil, 5)
        # The first batch's RFQ is listed again beside the new ones
        self._select(self._wizard(rice_a | oil_a | oil_b, self.cxo_2), oil_a)
        self.assertEqual(oil_a.designated_cxo_approver_id, self.cxo_2)
        self.assertEqual(rice_a.designated_cxo_approver_id, self.cxo_1)

    def test_selected_rfq_cannot_be_selected_again(self):
        rice_a = self._first_batch()
        rice_qty = rice_a.order_line.product_qty
        oil_a, oil_b = self._rfqs(self.oil, 5)
        with self.assertRaises(ValidationError):
            self._select(self._wizard(rice_a | oil_a | oil_b, self.cxo_2), rice_a | oil_a)
        self.assertEqual(rice_a.designated_cxo_approver_id, self.cxo_1)
        self.assertEqual(rice_a.order_line.product_qty, rice_qty)
        self.assertFalse(oil_a.is_selected_quote)

    def test_approved_rfq_keeps_its_cxo(self):
        rice_a = self._first_batch()
        rice_a.action_cxo_approve_po()
        oil_a, oil_b = self._rfqs(self.oil, 5)
        with self.assertRaises(ValidationError):
            self._select(self._wizard(rice_a | oil_a | oil_b, self.cxo_2), rice_a | oil_a)
        self.assertEqual(rice_a.designated_cxo_approver_id, self.cxo_1)
        self.assertTrue(rice_a.cxo_approved)

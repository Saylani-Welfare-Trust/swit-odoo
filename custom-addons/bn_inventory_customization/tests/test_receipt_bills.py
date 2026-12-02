from odoo.exceptions import UserError
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestReceiptBills(TransactionCase):
    """Several receipts (GRNs) of a purchase order: the receipts selected make
    one bill of what they received; the bill lists them, and a receipt is not
    billed twice."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        group = env.ref('bn_procurement_workflow.group_confirm_to_bill', raise_if_not_found=False)
        if group:
            env.user.groups_id = [(4, group.id)]
        cls.rice = env['product.product'].create({
            'name': 'GRN Rice', 'detailed_type': 'product', 'purchase_method': 'receive'})
        cls.vendor = env['res.partner'].create({'name': 'GRN Vendor'})

    def _order(self, qty=10, price=100):
        order = self.env['purchase.order'].create({'partner_id': self.vendor.id, 'order_line': [(0, 0, {
            'product_id': self.rice.id, 'product_qty': qty, 'price_unit': price})]})
        approvals = {f: True for f in ('cxo_approved', 'hod_approved', 'cfo_approved') if f in order._fields}
        if approvals:
            order.write(approvals)
        order.button_confirm()
        return order

    def _receive(self, picking, qty):
        """Receive ``qty`` on ``picking``: the rest goes on a backorder."""
        picking.move_ids.quantity = qty
        picking.move_ids.picked = True
        picking._action_done()
        return picking.backorder_ids

    def _two_receipts(self):
        order = self._order()
        first = order.picking_ids
        second = self._receive(first, 4)
        self._receive(second, 6)
        return order, first, second

    def _bill(self, pickings):
        action = pickings.action_create_bill()
        return self.env['account.move'].browse(action['res_id'])

    def test_each_receipt_billed_on_its_own(self):
        order, first, second = self._two_receipts()
        self.assertTrue(first.show_create_bill and second.show_create_bill)
        bill = self._bill(first)
        self.assertEqual(bill.move_type, 'in_invoice')
        self.assertEqual(bill.invoice_line_ids.quantity, 4)
        self.assertEqual(bill.invoice_line_ids.purchase_line_id, order.order_line)
        self.assertEqual(bill.receipt_picking_ids, first)
        self.assertEqual(bill.receipt_picking_count, 1)
        self.assertEqual(first.vendor_bill_ids, bill)
        self.assertTrue(first.is_billed)
        self.assertFalse(first.show_create_bill)
        self.assertTrue(second.show_create_bill)
        with self.assertRaises(UserError):
            first.action_create_bill()  # not twice
        bill2 = self._bill(second)
        self.assertEqual(bill2.invoice_line_ids.quantity, 6)
        self.assertEqual(order.invoice_status, 'invoiced')
        self.assertEqual(self.env['stock.picking'].search([
            ('id', 'in', (first | second).ids), ('is_billed', '=', False)]), self.env['stock.picking'])

    def test_receipts_billed_together(self):
        order, first, second = self._two_receipts()
        bill = self._bill(first | second)
        self.assertEqual(bill.invoice_line_ids.quantity, 10)
        self.assertEqual(bill.receipt_picking_ids, first | second)
        self.assertEqual(bill.amount_untaxed, 1000)
        action = bill.action_view_receipt_pickings()
        self.assertEqual(self.env['stock.picking'].search(action['domain']), first | second)

    def test_cancelled_bill_frees_the_receipt(self):
        order, first, second = self._two_receipts()
        bill = self._bill(first)
        bill.button_cancel()
        self.assertFalse(first.is_billed)
        self.assertTrue(first.show_create_bill)
        self.assertEqual(self._bill(first).invoice_line_ids.quantity, 4)

    def test_returned_quantity_not_billed(self):
        order, first, second = self._two_receipts()
        wizard = Form(self.env['stock.return.picking'].with_context(
            active_id=first.id, active_ids=first.ids, active_model='stock.picking')).save()
        wizard.product_return_moves.quantity = 1
        returned = self.env['stock.picking'].browse(wizard.create_returns()['res_id'])
        returned.move_ids.quantity = 1
        returned.move_ids.picked = True
        returned._action_done()
        self.assertEqual(self._bill(first).invoice_line_ids.quantity, 3)

    def test_receipts_of_two_orders_refused(self):
        _order, first, _second = self._two_receipts()
        other = self._order(qty=2)
        self._receive(other.picking_ids, 2)
        with self.assertRaises(UserError):
            (first | other.picking_ids).action_create_bill()

    def test_receipt_not_done_refused(self):
        order = self._order()
        with self.assertRaises(UserError):
            order.picking_ids.action_create_bill()

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestRfqLockFollowsRfqs(TransactionCase):
    """What a Purchase Request line keeps on its RFQs follows the quantities
    left on them: 10 sent out to 3 vendors, each RFQ lowered to 1, keeps 1."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(su=True)
        cls.product = cls.env['product.product'].create({'name': 'Lock Rice', 'detailed_type': 'consu'})
        cls.other = cls.env['product.product'].create({'name': 'Lock Oil', 'detailed_type': 'consu'})
        cls.vendors = cls.env['res.partner'].create([{'name': 'Lock Vendor %s' % i} for i in range(3)])

    def _request(self, qty=10, product=None):
        request = self.env['purchase.requisition'].create({
            'line_ids': [(0, 0, {'product_id': (product or self.product).id, 'product_qty': qty})]})
        states = dict(request._fields['state'].selection)
        request.state = 'procurement_approval' if 'procurement_approval' in states else 'in_progress'
        return request

    def _send_out(self, request, vendors, qty=None):
        wizard = self.env['vendor.selection.wizard'].with_context(
            active_id=request.id, active_model='purchase.requisition',
            default_source_requisition_id=request.id).create({'vendor_ids': [(6, 0, vendors.ids)]})
        values = {'selected': True}
        if qty is not None:
            values['qty_to_order'] = qty
        wizard.source_line_ids.write(values)
        before = request._get_all_rfqs()
        wizard.action_create_rfqs()
        return request._get_all_rfqs() - before

    def _rfq(self, request, vendor, qty, product=None):
        return self.env['purchase.order'].create({
            'partner_id': vendor.id, 'requisition_id': request.id,
            'order_line': [(0, 0, {'product_id': (product or self.product).id, 'product_qty': qty, 'price_unit': 1})]})

    def test_rfqs_lowered_give_back_the_rest(self):
        request = self._request()
        rfqs = self._send_out(request, self.vendors)
        line = request.line_ids
        self.assertEqual(len(rfqs), 3)
        self.assertEqual(line.locked_qty, 10)
        for rfq in rfqs:
            rfq.order_line.product_qty = 1
        self.assertEqual(line.locked_qty, 1)
        self.assertEqual(line.remaining_qty, 9)
        self.assertFalse(line.is_locked)
        self.assertTrue(request._can_create_rfqs(), 'the 9 left can go out on a new RFQ')
        self.assertIn('Quantities on RFQs changed', request.message_ids[0].body)
        # the rest goes out on a new RFQ
        new = self._send_out(request, self.vendors[0])
        self.assertEqual(new.order_line.product_qty, 9)
        self.assertEqual(line.locked_qty, 10)
        self.assertTrue(line.is_locked)

    def test_raised_back_up_to_what_was_sent_out(self):
        request = self._request()
        rfqs = self._send_out(request, self.vendors)
        rfqs.order_line.product_qty = 1
        line = request.line_ids
        rfqs[0].order_line.product_qty = 5
        self.assertEqual(line.locked_qty, 5, 'the vendors quote for the same goods: the largest RFQ counts')
        rfqs.order_line.product_qty = 10
        self.assertEqual(line.locked_qty, 10)
        rfqs[0].order_line.product_qty = 15
        self.assertEqual(line.locked_qty, 10, 'never more than the batch sent out')

    def test_raise_refused_once_the_rest_went_out_again(self):
        request = self._request()
        rfqs = self._send_out(request, self.vendors[:2])
        rfqs.order_line.product_qty = 1
        self._send_out(request, self.vendors[2])  # the 9 left go out
        line = request.line_ids
        self.assertEqual(line.locked_qty, 10)
        with self.assertRaises(ValidationError):
            rfqs[0].order_line.product_qty = 3
        self.assertEqual(line.locked_qty, 10)

    def test_line_removed_from_every_rfq(self):
        request = self._request()
        rfqs = self._send_out(request, self.vendors[:2])
        line = request.line_ids
        rfqs[0].order_line.unlink()
        self.assertEqual(line.locked_qty, 10, 'the other vendor still quotes for 10')
        rfqs[1].order_line.unlink()
        self.assertEqual(line.locked_qty, 0)
        self.assertEqual(line.remaining_qty, 10)
        # put back on the RFQ: taken again
        rfqs[1].write({'order_line': [(0, 0, {'product_id': self.product.id, 'product_qty': 4, 'price_unit': 1})]})
        self.assertEqual(line.locked_qty, 4)

    def test_unit_of_measure_on_the_rfq(self):
        dozen = self.env.ref('uom.product_uom_dozen')
        request = self._request(qty=24)
        rfqs = self._send_out(request, self.vendors[0])
        rfqs.order_line.write({'product_uom': dozen.id, 'product_qty': 1})
        self.assertEqual(request.line_ids.locked_qty, 12)

    def test_consolidated_rfq_shared_oldest_first(self):
        first, second = self._request(qty=6), self._request(qty=4)
        rfq = self._rfq(first, self.vendors[0], 10)
        first.line_ids._lock_quantity(6, rfq)
        second.line_ids._lock_quantity(4, rfq)
        rfq.order_line.product_qty = 7
        self.assertEqual(first.line_ids.locked_qty, 6)
        self.assertEqual(second.line_ids.locked_qty, 1)
        rfq.order_line.product_qty = 3
        self.assertEqual(first.line_ids.locked_qty, 3)
        self.assertEqual(second.line_ids.locked_qty, 0)

    def test_other_products_and_cancel_untouched(self):
        request = self._request()
        rfqs = self._send_out(request, self.vendors[:2])
        line = request.line_ids
        rfqs[0].write({'order_line': [(0, 0, {'product_id': self.other.id, 'product_qty': 3, 'price_unit': 1})]})
        self.assertEqual(line.locked_qty, 10)
        rfqs.order_line.filtered(lambda l: l.product_id == self.product).write({'product_qty': 2})
        self.assertEqual(line.locked_qty, 2)
        rfqs.button_cancel()
        self.assertEqual(line.locked_qty, 0)
        self.assertEqual(line.remaining_qty, 10)
        rfqs[0].button_draft()
        self.assertEqual(line.locked_qty, 2, 'set back to draft: takes back what it held')

    def test_rfq_without_batch_not_touched(self):
        request = self._request()
        rfq = self._rfq(request, self.vendors[0], 10)
        request.line_ids._lock_quantity(10)  # recorded before batches existed
        rfq.order_line.product_qty = 1
        self.assertEqual(request.line_ids.locked_qty, 10)

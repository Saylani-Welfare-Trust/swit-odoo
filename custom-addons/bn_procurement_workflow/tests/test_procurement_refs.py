from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestProcurementRefs(TransactionCase):
    """MR -> PR -> RFQ -> PO -> GRN: each document carries the references of
    the documents it comes from, on the form and on its print."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        warehouse = env['stock.warehouse'].search([('company_id', '=', env.company.id)], limit=1)
        dest = env['stock.location'].create({
            'name': 'Refs Department Store', 'usage': 'internal', 'location_id': warehouse.view_location_id.id})
        cls.rice = env['product.product'].create({'name': 'Refs Rice', 'detailed_type': 'product'})
        cls.vendor = env['res.partner'].create({'name': 'Refs Vendor'})
        MR = env['material.request']
        cls.mr1, cls.mr2 = [MR.create({
            'request_type': 'internal', 'source_location_id': warehouse.lot_stock_id.id, 'dest_location_id': dest.id,
            'line_ids': [(0, 0, {'product_id': cls.rice.id, 'quantity': 5})]}) for _i in range(2)]
        # approved with nothing on hand: the whole quantity is a shortage to buy
        cls.mr1._approve_request()
        cls.mr2._approve_request()
        # the Material Request a purchaser picked on each Purchase Request
        PR = env['purchase.requisition']
        cls.pr1 = PR.create({'material_request_ids': [(6, 0, cls.mr1.ids)]})
        cls.pr2 = PR.create({'material_request_ids': [(6, 0, cls.mr2.ids)]})
        # through their approvals (tested elsewhere): RFQs are made from here
        (cls.pr1 | cls.pr2)._assign_reference_number()
        (cls.pr1 | cls.pr2).sudo().write({'state': 'in_progress'})

    def _rfq(self, **vals):
        return self.env['purchase.order'].create(dict({
            'partner_id': self.vendor.id, 'requisition_id': self.pr1.id,
            'order_line': [(0, 0, {'product_id': self.rice.id, 'product_qty': 5, 'price_unit': 10})]}, **vals))

    def _confirm(self, order):
        order.write({'cxo_approved': True, 'hod_approved': True, 'cfo_approved': True})
        order.button_confirm()

    def test_rfq_gets_its_own_number_and_its_sources(self):
        rfq = self._rfq(requisition_ids=[(6, 0, (self.pr1 | self.pr2).ids)])
        self.assertEqual(rfq.name, '/', 'the PO number comes at confirmation')
        self.assertTrue(rfq.rfq_number and rfq.rfq_number.startswith('RFQ/'))
        self.assertEqual(rfq.display_name, rfq.rfq_number, 'an RFQ shows its number, not "/"')
        self.assertEqual(rfq.ref_purchase_requests, ', '.join((self.pr1 | self.pr2).sorted('id').mapped('name')))
        self.assertEqual(rfq.ref_material_requests, ', '.join((self.mr1 | self.mr2).sorted('id').mapped('name')))
        self.assertNotEqual(self._rfq().rfq_number, rfq.rfq_number, 'each RFQ its own number')

    def test_po_keeps_its_rfq_number_and_the_grn_holds_the_whole_chain(self):
        rfq = self._rfq()
        rfq_number = rfq.rfq_number
        self._confirm(rfq)
        self.assertNotEqual(rfq.name, '/', 'confirmed: the PO number')
        self.assertEqual(rfq.rfq_number, rfq_number, 'the PO keeps its RFQ Number')
        grn = rfq.picking_ids
        self.assertTrue(grn)
        self.assertEqual(grn.ref_purchase_order, rfq.name)
        self.assertEqual(grn.ref_rfq_number, rfq_number)
        self.assertEqual(grn.ref_purchase_requests, self.pr1.name)
        self.assertEqual(grn.ref_material_requests, self.mr1.name)

    def test_a_pr_added_later_reaches_the_rfq(self):
        rfq = self._rfq()
        self.assertEqual(rfq.ref_material_requests, self.mr1.name)
        rfq.requisition_ids = [(4, self.pr2.id)]
        self.assertIn(self.pr2.name, rfq.ref_purchase_requests)
        self.assertIn(self.mr2.name, rfq.ref_material_requests)

    def test_prints_carry_the_references(self):
        rfq = self._rfq()
        Report = self.env['ir.actions.report']
        quotation = Report._render_qweb_html('purchase.report_purchase_quotation', rfq.ids)[0].decode()
        self.assertIn(rfq.rfq_number, quotation)
        self.assertIn(self.mr1.name, quotation)
        self.assertIn(self.pr1.name, quotation)
        requisition = Report._render_qweb_html('purchase_requisition.action_report_purchase_requisitions',
                                               self.pr1.ids)[0].decode()
        self.assertIn(self.mr1.name, requisition)
        self._confirm(rfq)
        order = Report._render_qweb_html('purchase.action_report_purchase_order', rfq.ids)[0].decode()
        for ref in (rfq.name, rfq.rfq_number, self.pr1.name, self.mr1.name):
            self.assertIn(ref, order)
        # the barcode image is not what is checked (and needs a drawing library)
        with patch.object(type(Report), 'barcode', lambda *args, **kwargs: b''):
            grn = Report._render_qweb_html('stock.action_report_picking', rfq.picking_ids.ids)[0].decode()
        for ref in (rfq.name, rfq.rfq_number, self.pr1.name, self.mr1.name):
            self.assertIn(ref, grn)
        self.assertNotIn('MR Number', grn, 'the PO number is no longer shown as the MR Number')

    def test_backfill_numbers_orders_without_one(self):
        rfq = self._rfq()
        rfq.rfq_number = False
        self.env['purchase.order']._backfill_rfq_number()
        self.assertTrue(rfq.rfq_number)

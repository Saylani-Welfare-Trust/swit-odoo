import importlib.util

from odoo.exceptions import ValidationError
from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBlanketOrder(TransactionCase):
    """A Blanket Order (its agreement type is marked so) follows Odoo's flow -
    Draft, Ongoing, Closed - while a Purchase Request keeps its own steps."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Type = cls.env['purchase.requisition.type']
        Type._setup_agreement_types()
        cls.blanket_type = Type.search([('is_blanket_order', '=', True)], limit=1)
        cls.request_type = Type._purchase_request_type()
        cls.vendor = cls.env['res.partner'].create({'name': 'Blanket Vendor'})
        cls.rice = cls.env['product.product'].create({'name': 'Blanket Rice', 'detailed_type': 'consu'})

    def _blanket(self, vendor=True):
        return self.env['purchase.requisition'].create({
            'type_id': self.blanket_type.id,
            'vendor_id': self.vendor.id if vendor else False,
            'line_ids': [(0, 0, {'product_id': self.rice.id, 'product_qty': 100, 'price_unit': 50})],
        })

    def test_types(self):
        self.assertTrue(self.blanket_type)
        self.assertTrue(self.request_type)
        self.assertFalse(self.request_type.is_blanket_order)
        self.assertEqual(self.env['purchase.requisition'].new({}).type_id, self.request_type,
                         'New makes a Purchase Request')
        # idempotent, and an admin's choice is kept
        self.env['purchase.requisition.type']._setup_agreement_types()
        self.assertEqual(self.env['purchase.requisition.type'].search_count([('is_blanket_order', '=', True)]), 1)

    def test_blanket_order_odoo_flow(self):
        blanket = self._blanket()
        self.assertTrue(blanket._is_blanket_order())
        self.assertFalse(blanket._can_create_rfqs())
        # Confirm: Odoo's, no Purchase Request confirmation right needed
        blanket.action_confirm()
        self.assertEqual(blanket.state, 'ongoing')
        self.assertEqual(blanket.state_blanket_order, 'ongoing')
        self.assertTrue(blanket.name and blanket.name != 'New')
        self.assertTrue(blanket.line_ids.supplier_info_ids, 'the vendor price list is filled')
        # a Purchase Order from it takes its vendor and lines
        order = self.env['purchase.order'].new({'requisition_id': blanket.id})
        order._onchange_requisition_id()
        self.assertEqual(order.partner_id, self.vendor)
        self.assertEqual(order.order_line.product_id, self.rice)
        self.assertEqual(order.order_line.price_unit, 50)
        blanket.action_done()
        self.assertEqual(blanket.state, 'done')
        self.assertFalse(blanket.line_ids.supplier_info_ids)

    def test_blanket_without_vendor_is_confirmed(self):
        blanket = self._blanket(vendor=False)
        blanket.action_confirm()
        self.assertEqual(blanket.state, 'in_progress')

    def test_purchase_request_steps_refused_on_blanket(self):
        blanket = self._blanket()
        for action in (blanket.action_procurement_approve, blanket.action_procurement_resume):
            with self.assertRaises(ValidationError):
                action()
        with self.assertRaises(ValidationError):
            blanket.action_procurement_defer('no')

    def test_purchase_request_flow_unchanged(self):
        request = self.env['purchase.requisition'].create({
            'line_ids': [(0, 0, {'product_id': self.rice.id, 'product_qty': 5})]})
        self.assertFalse(request._is_blanket_order())
        request.sudo().action_confirm()
        self.assertEqual(request.state, 'confirm')
        self.assertTrue(request.name.startswith(
            self.env['ir.sequence'].search([('code', '=', 'purchase_request_sequence')], limit=1).prefix or ''))

    def test_migration_moves_purchase_requests_off_the_blanket_type(self):
        """Before, every requisition went through the Purchase Request steps:
        those of the Blanket Order type become Purchase Requests, state kept;
        a draft one with a vendor (a Blanket Order being prepared) stays."""
        in_flight = self._blanket(vendor=False)
        in_flight.state = 'rfq_sent'
        closed = self._blanket()
        closed.state = 'done'
        prepared = self._blanket()
        path = get_module_path('bn_purchase_customization') + '/migrations/17.0.1.1.3/post-migrate.py'
        spec = importlib.util.spec_from_file_location('bn_pc_migration', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, '17.0.1.1.2')
        (in_flight | closed | prepared).invalidate_recordset()
        self.assertEqual(in_flight.type_id, self.request_type)
        self.assertEqual(in_flight.state, 'rfq_sent')
        self.assertEqual(closed.type_id, self.request_type)
        self.assertEqual(closed.state, 'done')
        self.assertEqual(prepared.type_id, self.blanket_type)

    def test_odoo_steps_follow_the_state(self):
        """Odoo's own Confirm / Validate / Close / Reset to Draft cannot skip
        the Purchase Request approvals (e.g. called by RPC on a Draft)."""
        request = self.env['purchase.requisition'].create({
            'line_ids': [(0, 0, {'product_id': self.rice.id, 'product_qty': 5})]})
        for action in (request.action_in_progress, request.action_open, request.action_done, request.action_draft):
            with self.assertRaises(ValidationError):
                action()
        self.assertEqual(request.state, 'draft')
        request.sudo().action_confirm()
        with self.assertRaises(ValidationError):
            request.action_in_progress()       # Confirm -> Confirmed skips the gates
        # the release, after the funds check, confirms it; the PO closes it
        request.state = 'funds_check'
        request.action_in_progress()
        self.assertEqual(request.state, 'in_progress')
        request.action_done()
        self.assertEqual(request.state, 'done')
        with self.assertRaises(ValidationError):
            request.action_draft()
        request.action_cancel()
        request.action_draft()
        self.assertEqual(request.state, 'draft')
        # a Blanket Order: Odoo's flow, in order
        blanket = self._blanket()
        with self.assertRaises(ValidationError):
            blanket.action_done()
        blanket.action_confirm()
        with self.assertRaises(ValidationError):
            blanket.action_draft()
        blanket.action_done()
        self.assertEqual(blanket.state, 'done')

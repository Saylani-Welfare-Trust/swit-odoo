from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMedicalEquipmentAutoTransfer(TransactionCase):
    """No Validate button: when the security deposit is received (POS, cleared
    cheque, Direct Deposit, or a request with no deposit due), the transfer is
    made automatically from the request's Warehouse and Source Location with its
    serials. A bounced cheque cancels it; a failure keeps the deposit."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        plan = env['account.analytic.plan'].search([('name', '=', 'Location')], limit=1) \
            or env['account.analytic.plan'].create({'name': 'Location'})
        cls.branch = env['account.analytic.account'].create({'name': 'AT Branch', 'plan_id': plan.id})
        cls.warehouse = env['stock.warehouse'].create({'name': 'AT WH', 'code': 'ATW', 'node_id': cls.branch.id})
        cls.shelf = env['stock.location'].create({'name': 'AT Shelf', 'location_id': cls.warehouse.lot_stock_id.id})
        cls.product = env['product.product'].create({
            'name': 'AT Bed', 'detailed_type': 'product', 'tracking': 'serial', 'is_medical_equipment': True})
        cls.category = env['medical.equipment.category'].create(
            {'name': 'AT Bed', 'product_id': cls.product.id, 'security_deposit': 1000})
        cls.donee = env['res.partner'].create({'name': 'AT Patient'})
        cls.lot = env['stock.lot'].create({'name': 'AT-1', 'product_id': cls.product.id,
                                           'company_id': env.company.id})
        env['stock.quant']._update_available_quantity(cls.product, cls.shelf, 1, lot_id=cls.lot)

    def _request(self, state='approved'):
        request = self.env['medical.equipment'].create({
            'donee_id': self.donee.id, 'actual_amount': 1000, 'service_node_id': self.branch.id,
            'medical_equipment_line_ids': [(0, 0, {'medical_equipment_category_id': self.category.id,
                                                   'lot_ids': [(6, 0, self.lot.ids)], 'quantity': 1})]})
        request.write({'state': state})
        return request

    def test_starts_where_the_serial_is(self):
        request = self._request()
        self.assertEqual(request.warehouse_id, self.warehouse)
        self.assertIn(request.source_location_id, (self.warehouse.lot_stock_id, self.shelf))

    def test_deposit_paid_makes_the_transfer(self):
        """POS payment and Direct Deposit both receive the deposit as 'paid'."""
        request = self._request()
        self.assertFalse(request.picking_id, 'nothing before the deposit')
        request._receive_security_deposit('paid')
        self.assertEqual(request.state, 'sd_received')
        picking = request.picking_id
        self.assertTrue(picking)
        self.assertEqual(picking.picking_type_id, self.warehouse._program_type('medical_equipment'))
        self.assertEqual(picking.location_id, request.source_location_id)
        self.assertEqual(picking.state, 'assigned')
        self.assertEqual(picking.move_line_ids.lot_id, self.lot)
        self.assertEqual(picking.move_line_ids.location_id, self.shelf)
        # received again (e.g. twice while offline): no second transfer
        request._receive_security_deposit('paid')
        request.write({'state': 'sd_received'})
        self.assertEqual(self.env['stock.picking'].search_count(
            [('source_record_ref', '=', '%s,%s' % (request._name, request.id))]), 1)
        # settled at the POS: still the same transfer
        request.state = 'payment_received'
        self.assertEqual(request.picking_id, picking)
        picking.button_validate()
        self.assertEqual(request.state, 'validate')

    def test_cheque_waits_then_clears(self):
        request = self._request(state='cfo_approval')
        request._receive_security_deposit('pending')
        self.assertFalse(request.picking_id, 'the cheque is not cleared yet')
        request._receive_security_deposit('paid')
        self.assertTrue(request.picking_id)

    def test_bounced_cheque_cancels_the_transfer(self):
        request = self._request(state='cfo_approval')
        request._receive_security_deposit('paid')
        picking = request.picking_id
        request._bounce_security_deposit()
        self.assertEqual(picking.state, 'cancel')
        self.assertFalse(request.picking_id)
        self.assertEqual(request.state, 'cfo_approval')
        self.assertFalse(request.me_transfer_error)
        # paid again: a new transfer
        request._receive_security_deposit('paid')
        self.assertNotEqual(request.picking_id, picking)
        self.assertEqual(request.picking_id.state, 'assigned')

    def test_no_deposit_due_makes_the_transfer(self):
        """A 0% request goes to Security Received on Approval 2."""
        request = self._request(state='ceo_approval')
        request.write({'state': 'sd_received'})
        self.assertTrue(request.picking_id)

    def test_serial_not_in_the_source_keeps_the_deposit(self):
        request = self._request()
        other = self.env['stock.warehouse'].create({'name': 'AT Other', 'code': 'ATO'})
        request.write({'warehouse_id': other.id})
        self.assertEqual(request.source_location_id.warehouse_id, other)
        request._receive_security_deposit('paid')
        self.assertEqual(request.state, 'sd_received', 'the deposit is received anyway')
        self.assertFalse(request.picking_id)
        self.assertIn('AT-1', request.me_transfer_error)
        self.assertTrue(request.sd_slip_id)
        with self.assertRaises(UserError):
            request.action_create_transfer()
        request.write({'warehouse_id': self.warehouse.id})
        request.action_create_transfer()
        self.assertTrue(request.picking_id)
        self.assertFalse(request.me_transfer_error)

    def test_return_comes_back_into_the_source_location(self):
        request = self._request()
        request._receive_security_deposit('paid')
        request.picking_id.location_id = self.shelf
        request.picking_id.button_validate()
        self.assertEqual(request.state, 'validate')
        self.assertEqual(request.source_location_id, self.shelf)
        request.action_return()
        self.assertEqual(request.return_picking_id.location_dest_id, self.shelf)
        self.assertEqual(self.env['stock.quant']._get_available_quantity(self.product, self.shelf, lot_id=self.lot), 1)

    def test_create_transfer_needs_the_medical_group(self):
        request = self._request()
        request._receive_security_deposit('paid')
        request.picking_id.action_cancel()
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'at_plain', 'login': 'at_plain', 'all_nodes': True,
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id])]})
        with self.assertRaises(UserError):
            request.with_user(user).action_create_transfer()

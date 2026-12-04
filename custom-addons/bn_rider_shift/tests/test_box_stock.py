# -*- coding: utf-8 -*-
"""Stock of a donation box through its life: out of stock when its request is
approved (deployed), back into stock when returned, written off when lost."""
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .test_closed_box import BoxFlowCase


@tagged('post_install', '-at_install')
class TestBoxStock(BoxFlowCase):

    def _qty(self, location):
        return self.env['stock.quant']._get_available_quantity(
            self.product, location, lot_id=self.lot, strict=True, allow_negative=True)

    def _lost(self, registration, recovered):
        officer = self.env['hr.employee'].create({'name': 'Officer O', 'analytic_account_id': self.zone.id})
        complaint = self._complaint(registration, box_status='missing', complain_officer_id=officer.id,
                                    complain_officer_remark='reported', box_recovered=recovered)
        complaint.action_process()
        complaint.action_resolve()
        return complaint

    def test_deployed_box_is_out_of_stock(self):
        registration = self._install('L-1')
        request = registration.donation_box_request_id
        self.assertNotIn(request.destination_location_id.usage, ('internal', 'transit', 'view'))
        self.assertTrue(request.destination_location_id.is_donation_box_location)
        self.assertEqual(self._qty(request.source_location_id), 0)
        self.assertEqual(self._qty(request.destination_location_id), 1)

    def test_lost_box_written_off(self):
        registration = self._install('L-2')
        request = registration.donation_box_request_id
        complaint = self._lost(registration, recovered=False)
        self.assertEqual(complaint.status, 'not_recovered')
        loss = complaint.loss_picking_id
        self.assertEqual(loss.state, 'done')
        self.assertEqual(loss.location_id, request.destination_location_id)
        self.assertEqual(loss.location_dest_id, self.product.property_stock_inventory)
        self.assertEqual(loss.move_line_ids.lot_id, self.lot)
        self.assertEqual(self._qty(request.destination_location_id), 0, 'no longer listed as deployed')
        self.assertTrue(self.lot.lot_consume, 'a lost box cannot be allocated')

    def test_recovered_box_allocated_only_once_back_in_stock(self):
        registration = self._install('L-3')
        request = registration.donation_box_request_id
        complaint = self._lost(registration, recovered=True)
        self.assertEqual(complaint.status, 'resolved')
        self.assertFalse(complaint.loss_picking_id)
        self.assertTrue(self.lot.lot_consume, 'still outside: not offered for a new request yet')
        complaint.action_return()
        self.assertFalse(self.lot.lot_consume)
        self.assertEqual(self._qty(request.source_location_id), 1, 'back in stock')
        self.assertEqual(self._qty(request.destination_location_id), 0)

    def test_destination_must_be_outside_stock(self):
        request = self.env['donation.box.request'].create({
            'rider_id': self.installer.id, 'warehouse_id': self.warehouse.id})
        with self.assertRaises(ValidationError):
            request.destination_location_id = self.warehouse.lot_stock_id
        with self.assertRaises(ValidationError):
            request.source_location_id = self.env.ref('stock.stock_location_customers')

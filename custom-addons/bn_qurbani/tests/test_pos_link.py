from odoo.tests import tagged

from odoo.addons.bn_pos_order.tests.common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestQurbaniPosLink(PosSessionCase):
    """A Qurbani booked at the POS is linked to the order that pays it (the
    POS sends the booking in the order's extra_data)."""

    def test_booking_linked_to_its_order(self):
        booking = self.env['qurbani.order'].create({'donor_id': self.partner.id})
        order = self._order([(self.cash, 100)])
        order.qurbani = True
        documents = order._pos_documents({'qurbani': {'qurbani_id': booking.id, 'record_number': booking.name}})
        self.assertIn(booking, documents)
        for records in documents:
            if records and hasattr(records, '_link_pos'):
                records._link_pos(order)
        self.assertEqual((booking.pos_order_id, booking.pos_session_id), (order, self.session))
        self.assertTrue(order.qurbani)
        self.assertFalse(any(order._pos_documents({})), "an order without a booking links nothing")

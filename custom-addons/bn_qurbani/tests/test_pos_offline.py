"""Qurbani at the POS, also offline: the POS keeps the slots and days; a
Qurbani sold offline is booked when the paid order arrives, once, in the
next free slot if its slot filled up meanwhile, else the order is kept and
marked Qurbani to Book."""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from ..models.pos_order import _pos_slot


@tagged('post_install', '-at_install')
class TestQurbaniPosOffline(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        env['hijri'].search([('approved', '=', True)]).write({'approved': False})
        cls.hijri = env['hijri'].create({'name': 'QOFF 1447'})
        cls.day = env['qurbani.day'].create({'name': 'QOFF Day 1', 'date': fields.Date.today() + timedelta(days=30)})
        Location = env['stock.location']
        parent = env.ref('stock.stock_location_locations')
        cls.city = Location.create({'name': 'QOFF City', 'location_id': parent.id})
        cls.slaughter_loc = Location.create({'name': 'QOFF Slaughter', 'location_id': cls.city.id})
        cls.dist_loc = Location.create({'name': 'QOFF Point', 'location_id': cls.city.id})
        cls.goat = env['product.product'].create({'name': 'QOFF Goat', 'detailed_type': 'product'})
        categ = env['product.category'].create({'name': 'Qurbani QOFF'})
        cls.hissa = env['product.product'].create({
            'name': 'QOFF Goat Hissa', 'detailed_type': 'product', 'available_in_pos': True,
            'is_livestock': True, 'categ_id': categ.id, 'lst_price': 100, 'taxes_id': [(5,)]})
        cls.early = cls._slot(8.0, 9.0)
        cls.late = cls._slot(9.0, 10.0)
        journal = env['account.journal'].create({'name': 'QOFF Cash', 'code': 'QOC', 'type': 'cash'})
        cls.cash = env['pos.payment.method'].create({'name': 'QOFF Cash', 'journal_id': journal.id})
        cls.config = env['pos.config'].create({'name': 'QOFF Counter', 'payment_method_ids': [(6, 0, cls.cash.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.donor = env['res.partner'].create({'name': 'QOFF Donor'})
        cls.n = 0

    @classmethod
    def _slot(cls, start, end):
        env = cls.env
        slaughter = env['slaughter.schedule'].create({
            'day_id': cls.day.id, 'hijri_id': cls.hijri.id, 'city_location_id': cls.city.id,
            'location_id': cls.slaughter_loc.id, 'inventory_product_id': cls.goat.id,
            'start_time': start, 'end_time': end})
        env['distribution.schedule'].create({
            'day_id': cls.day.id, 'hijri_id': cls.hijri.id, 'inventory_product_id': cls.goat.id,
            'slaughter_location_id': cls.slaughter_loc.id, 'location_id': cls.dist_loc.id,
            'pos_product_ids': [(6, 0, cls.hissa.ids)], 'slaughter_schedule_id': slaughter.id,
            'start_time': start + 2, 'end_time': end + 2})
        return env['qurbani.slaughter.slot.demand'].create({
            'day_id': cls.day.id, 'hijri_id': cls.hijri.id, 'slaughter_location_id': cls.slaughter_loc.id,
            'inventory_product_id': cls.goat.id, 'start_time': start, 'end_time': end, 'demand': 2})

    def _offered(self):
        """The slot the POS offers now (the last one with room, for this product)."""
        details = self.env['distribution.schedule'].get_distribution_details(self.hissa.id)
        return details['QOFF City']['QOFF Point'][0]

    def _send(self, raw, ref=None, qty=1):
        """A paid order sold offline, as the POS sends it."""
        type(self).n += 1
        uid = '90006-001-%04d' % self.n
        amount = 100.0 * qty
        date = fields.Datetime.to_string(fields.Datetime.now())
        booking_line = {'product_id': self.hissa.id, 'quantity': qty, 'price': 100,
                        'qurbani_schedule': {'name': 'Ali Khan', 'city': 'QOFF City', 'location': 'QOFF Point',
                                             'slot': _pos_slot(raw)}, 'remarks': 'Ali Khan'}
        line = {'product_id': self.hissa.id, 'qty': qty, 'price_unit': 100, 'price_subtotal': amount,
                'price_subtotal_incl': amount, 'discount': 0, 'tax_ids': [[6, 0, []]]}
        ui = {'id': uid, 'to_invoice': False, 'data': {
            'name': 'Order %s' % uid, 'uid': uid, 'sequence_number': 1, 'qurbani': True,
            'amount_paid': amount, 'amount_total': amount, 'amount_tax': 0, 'amount_return': 0,
            'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
            'partner_id': self.donor.id, 'user_id': self.env.uid, 'creation_date': date, 'date_order': date,
            'fiscal_position_id': False, 'lines': [[0, 0, line]],
            'extra_data': {'qurbani_booking': {'offline_ref': ref or 'QRB-%s' % uid, 'order_lines': [booking_line]}},
            'statement_ids': [[0, 0, {'name': date, 'payment_method_id': self.cash.id, 'amount': amount}]]}}
        self.env['pos.order'].create_from_ui([ui])
        return self.env['pos.order'].search([('pos_reference', '=', 'Order %s' % uid)])

    def _booking(self, order):
        return self.env['qurbani.order'].search([('pos_order_id', '=', order.id)])

    # -- what the POS keeps -------------------------------------------------

    def test_kept_slots_and_days(self):
        data = self.env['distribution.schedule'].bn_pos_qurbani_offline([self.hissa.id])
        slot = data['slots'][str(self.hissa.id)]['QOFF City']['QOFF Point'][0]
        self.assertEqual(slot['slot_demand_id'], self.late.id)
        self.assertEqual(slot['remaining_hissa'], 2)
        day = next(d for d in data['days'] if d['id'] == self.day.id)
        self.assertEqual(day['date'], fields.Date.to_string(self.day.date))

    # -- the order arrives ----------------------------------------------------

    def test_booked_when_the_order_arrives(self):
        order = self._send(self._offered())
        booking = self._booking(order)
        self.assertEqual(len(booking), 1)
        self.assertTrue(order.qurbani)
        self.assertFalse(order.qurbani_to_book)
        self.assertEqual(booking.donor_id, self.donor)
        self.assertEqual(booking.qurbani_order_line_ids.hissa_name, 'Ali Khan')
        self.assertEqual(self.late.booked_hissa, 1)

    def test_sent_twice_booked_once(self):
        raw = self._offered()
        first = self._send(raw, ref='QRB-SAME')
        booking = self._booking(first)
        Qurbani = self.env['qurbani.order']
        # the same request again (a retry after the order was saved)
        self.assertEqual(first._qurbani_book_offline({'offline_ref': 'QRB-SAME', 'order_lines': []}), booking)
        self.assertEqual(Qurbani.search_count([('pos_offline_ref', '=', 'QRB-SAME')]), 1)
        self.assertEqual(self.late.booked_hissa, 1)
        self.assertEqual(booking.pos_offline_ref, 'QRB-SAME')

    def test_full_slot_books_the_next_free_slot(self):
        raw = self._offered()
        self.late.booked_hissa = 2  # filled up meanwhile by other counters
        order = self._send(raw)
        booking = self._booking(order)
        self.assertEqual(len(booking), 1)
        self.assertFalse(order.qurbani_to_book)
        self.assertEqual(self.early.booked_hissa, 1)
        self.assertEqual(booking.qurbani_order_line_ids.slaughter_start_time, 8.0)
        self.assertIn('was full', order.note)
        notes = ' '.join(str(b) for b in booking.message_ids.mapped('body'))
        self.assertIn('was full', notes)

    @mute_logger('odoo.addons.bn_qurbani.models.pos_order')
    def test_nothing_free_keeps_the_order_to_book(self):
        raw = self._offered()
        (self.late | self.early).write({'booked_hissa': 2})
        order = self._send(raw)
        self.assertEqual(order.state, 'paid')
        self.assertFalse(self._booking(order))
        self.assertTrue(order.qurbani_to_book)
        self.assertIn('Qurbani not booked', order.note)
        self.assertIn(order, self.env['pos.order'].search([('qurbani_to_book', '=', True)]))

    def test_booked_by_hand_only_for_the_pos_administrator(self):
        (self.late | self.early).write({'booked_hissa': 2})
        with mute_logger('odoo.addons.bn_qurbani.models.pos_order'):
            order = self._send(_raw(self.late, self.day))
        user = self.env['res.users'].create({
            'name': 'QOFF Cashier', 'login': 'qoff_cashier',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref('point_of_sale.group_pos_user').id])]})
        with self.assertRaises(AccessError):
            order.with_user(user).action_qurbani_booked()
        order.action_qurbani_booked()
        self.assertFalse(order.qurbani_to_book)


def _raw(demand, day):
    """A slot as get_distribution_details gives it (for a slot no longer offered)."""
    return {
        'id': 0, 'day': day.name, 'day_id': day.id, 'product': demand.inventory_product_id.name,
        'slaughter_location_id': demand.slaughter_location_id.id,
        'slaughter_start_time': demand.start_time, 'slaughter_end_time': demand.end_time,
        'distribution_location_id': False, 'distribution_start_time': 0, 'distribution_end_time': 0,
        'remaining_hissa': 0, 'slot_demand_id': demand.id,
    }

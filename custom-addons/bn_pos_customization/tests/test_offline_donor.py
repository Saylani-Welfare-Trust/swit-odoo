from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestOfflineDonor(TransactionCase):
    """A donor created on the POS while offline travels with its orders: the
    server creates the contact when they arrive, once, and the donation is never
    lost because of its donor."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        journal = env['account.journal'].create({'name': 'OFD Cash', 'code': 'OFDC', 'type': 'cash'})
        cls.cash = env['pos.payment.method'].create({'name': 'OFD Cash', 'journal_id': journal.id})
        cls.config = env['pos.config'].create({'name': 'OFD Counter', 'payment_method_ids': [(6, 0, cls.cash.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.donation = env['product.product'].create({'name': 'OFD Donation', 'detailed_type': 'service',
                                                      'available_in_pos': True, 'taxes_id': [(5,)]})
        cls.pakistan = env.ref('base.pk')

    def _ui(self, n, offline=None, partner_id=False):
        date = '2026-12-05 11:00:00'
        line = {'product_id': self.donation.id, 'qty': 1, 'price_unit': 500, 'price_subtotal': 500,
                'price_subtotal_incl': 500, 'discount': 0, 'tax_ids': [[6, 0, []]]}
        data = {'name': 'Order 99001-001-%04d' % n, 'uid': '99001-001-%04d' % n, 'sequence_number': n,
                'amount_paid': 500, 'amount_total': 500, 'amount_tax': 0, 'amount_return': 0,
                'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
                'partner_id': partner_id, 'user_id': self.env.uid, 'creation_date': date, 'date_order': date,
                'fiscal_position_id': False, 'lines': [[0, 0, line]],
                'statement_ids': [[0, 0, {'name': date, 'payment_method_id': self.cash.id, 'amount': 500}]]}
        if offline:
            data['bn_offline_partner'] = offline
        return {'id': 'ofd-%s' % n, 'to_invoice': False, 'data': data}

    def _offline(self, ref, **vals):
        return {'ref': ref, 'vals': dict({'name': 'Offline Donor', 'donor_type': 'individual',
                                          'country_code_id': '92'}, **vals)}

    def _sync(self, *uis):
        result = self.env['pos.order'].create_from_ui(list(uis))
        return result, self.env['pos.order'].browse([r['id'] for r in result])

    def test_donor_created_with_its_orders_once(self):
        info = self._offline('s1-ref-a', name='Ahmed Offline', mobile='3001234567')
        result, orders = self._sync(self._ui(1, info, -101), self._ui(2, info, -101))
        donor = orders[0].partner_id
        self.assertTrue(donor, "the order has its donor")
        self.assertEqual(orders.partner_id, donor, "both orders, one contact")
        self.assertEqual(donor.name, 'Ahmed Offline')
        self.assertEqual(donor.pos_offline_ref, 's1-ref-a')
        self.assertEqual(result[0]['bn_offline_partner'], {'ref': 's1-ref-a', 'id': donor.id})
        # a later order of the same offline donor (sent in another batch) finds it again
        _result, later = self._sync(self._ui(3, info, -101))
        self.assertEqual(later.partner_id, donor)

    def test_existing_person_is_reused(self):
        info = self._offline('s1-ref-b', name='Bilal Offline', mobile='3007654321')
        _result, first = self._sync(self._ui(4, info, -102))
        again = self._offline('s1-ref-c', name='Bilal Offline', mobile='3007654321')
        _result, second = self._sync(self._ui(5, again, -103))
        self.assertEqual(second.partner_id, first.partner_id, "same mobile: the person already registered")

    def test_donation_kept_when_donor_cannot_be_saved(self):
        info = self._offline('s1-ref-d', name='Refused Donor')
        Partner = type(self.env['res.partner'])
        with patch.object(Partner, 'create_from_ui', side_effect=ValidationError('refused'), autospec=True), \
                self.assertLogs('odoo.addons.bn_pos_customization.models.pos_order', level='ERROR'):
            _result, order = self._sync(self._ui(6, info, -104))
        self.assertTrue(order.exists())
        self.assertFalse(order.partner_id)
        self.assertEqual(order.amount_total, 500)

    def test_temporary_id_without_details_is_dropped(self):
        _result, order = self._sync(self._ui(7, None, -105))
        self.assertFalse(order.partner_id)

    def test_offline_donor_without_mobile_or_cnic(self):
        """An older POS may still send one: the server refuses the donor, the
        donation is kept without it."""
        info = self._offline('s1-ref-e', name='No Number Offline')
        with self.assertLogs('odoo.addons.bn_pos_customization.models.pos_order', level='ERROR'):
            _result, order = self._sync(self._ui(8, info, -106))
        self.assertEqual(order.state, 'paid')
        self.assertFalse(order.partner_id)
        self.assertFalse(self.env['res.partner'].search([('name', '=', 'No Number Offline')]))

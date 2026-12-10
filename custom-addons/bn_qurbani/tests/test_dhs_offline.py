from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestQurbaniDhsOffline(TransactionCase):
    """A Home Service order saved offline and sent twice (sync retry) books
    its Qurbani hissa once."""

    def test_resent_order_books_once(self):
        env = self.env
        env['ir.config_parameter'].sudo().set_param('enable_qurbani', True)
        product = env['product.product'].create({'name': 'QDHS Service', 'detailed_type': 'service'})
        donor = env['res.partner'].create({'name': 'QDHS Donor'})
        data = {'offline_ref': 'DHS-1-261208-120000-QRBN', 'donor_id': donor.id, 'address': 'x',
                'service_charges': 0, 'favor': 'Family',
                'order_lines': [{'product_id': product.id, 'quantity': 1, 'price': 100}]}
        Order = type(env['qurbani.order'])
        calls = []
        with patch.object(Order, '_book_qurbani', lambda self, d: calls.append(d) or False):
            first = env['donation.home.service'].create_dhs_record(dict(data))
            again = env['donation.home.service'].create_dhs_record(dict(data))
        self.assertEqual(again['id'], first['id'])
        self.assertTrue(again['already'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(env['donation.home.service'].browse(first['id']).favor, 'Family')

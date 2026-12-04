from odoo.tests import tagged

from .common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestReceiptNumber(PosSessionCase):
    """Every paid order has its own receipt number (the end of the DN #), not
    only those sent by the POS screen: no DN # ends in 0000."""

    def test_order_paid_in_the_backend(self):
        order = self._order([(self.cash, 500)])
        self.assertTrue(order.pos_order_seq, 'numbered when paid')
        self.assertFalse(order._dn_number().endswith('-0000'))

    def test_refund_has_its_own_number(self):
        order = self._order([(self.cash, 500)])
        refund = self.env['pos.order'].browse(order.refund()['res_id'])
        self.assertFalse(refund.pos_order_seq, 'not the number of the order it refunds')
        refund.add_payment({'pos_order_id': refund.id, 'amount': refund.amount_total,
                            'payment_method_id': self.cash.id})
        refund.action_pos_order_paid()
        self.assertTrue(refund.pos_order_seq)
        self.assertNotEqual(refund.pos_order_seq, order.pos_order_seq)

    def test_fill_missing_numbers(self):
        """The orders paid before the fix get a number, and the DN # already
        stored with 0000 is corrected."""
        order = self._order([(self.cash, 500)])
        old_dn = order._dn_number().rsplit('-', 1)[0] + '-0000'
        vals = {'pos_order_seq': False, 'source_document': old_dn}
        if 'dn_number' in order._fields:  # the DN # stored when paid (bn_livestock_slaugther)
            vals['dn_number'] = old_dn
        order.write(vals)
        filled = self.env['pos.order']._fill_missing_pos_order_seq()
        self.assertIn(order, filled)
        self.assertTrue(order.pos_order_seq)
        self.assertEqual(order.source_document, order._dn_number())
        self.assertFalse(self.env['pos.order']._fill_missing_pos_order_seq() & order, 'once')

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAdvanceDonationPosRefund(TransactionCase):
    """A cash POS order selling an advance donation product makes its paid
    receipt; the order refunded from the backend cancels the receipt, unless
    an advance donation already uses it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        journal = env['account.journal'].create({'name': 'ADR Cash', 'code': 'ADRC', 'type': 'cash'})
        cls.cash = env['pos.payment.method'].create({'name': 'ADR Cash', 'journal_id': journal.id})
        cls.config = env['pos.config'].create({'name': 'ADR Counter', 'payment_method_ids': [(6, 0, cls.cash.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.product = env['product.product'].create({
            'name': 'ADR Goat', 'detailed_type': 'service', 'available_in_pos': True, 'taxes_id': [(5,)]})
        cls.product.product_tmpl_id.is_advance_donation = True
        cls.donor = env['res.partner'].create({'name': 'ADR Donor'})
        cls.n = 0

    def _send(self, amount=5000):
        type(self).n += 1
        uid = '90011-001-%04d' % self.n
        date = fields.Datetime.to_string(fields.Datetime.now())
        line = {'product_id': self.product.id, 'qty': 1, 'price_unit': amount, 'price_subtotal': amount,
                'price_subtotal_incl': amount, 'discount': 0, 'tax_ids': [[6, 0, []]]}
        ui = {'id': uid, 'to_invoice': False, 'data': {
            'name': 'Order %s' % uid, 'uid': uid, 'sequence_number': 1,
            'amount_paid': amount, 'amount_total': amount, 'amount_tax': 0, 'amount_return': 0,
            'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
            'partner_id': self.donor.id, 'user_id': self.env.uid, 'creation_date': date, 'date_order': date,
            'fiscal_position_id': False, 'lines': [[0, 0, line]],
            'statement_ids': [[0, 0, {'name': date, 'payment_method_id': self.cash.id, 'amount': amount}]]}}
        Order = self.env['pos.order']
        order = Order.browse(Order.create_from_ui([ui])[0]['id'])
        receipt = self.env['advance.donation.receipt'].search([('pos_order_id', '=', order.id)])
        self.assertEqual((len(receipt), receipt.state), (1, 'paid'))
        return order, receipt

    def _refund(self, order):
        refund = self.env['pos.order'].browse(order.refund()['res_id'])
        refund.add_payment({'pos_order_id': refund.id, 'amount': refund.amount_total,
                            'payment_method_id': self.cash.id})
        refund.action_pos_order_paid()
        return refund

    def test_refund_cancels_the_receipt(self):
        order, receipt = self._send()
        self._refund(order)
        self.assertEqual(receipt.state, 'cancel')
        self.assertEqual(self.env['advance.donation.receipt'].search_count([('donor_id', '=', self.donor.id)]), 1,
                         'the refund makes no receipt')

    def test_refund_refused_when_the_receipt_is_used(self):
        order, receipt = self._send()
        receipt.donation_id = self.env['advance.donation'].create({
            'donor_id': self.donor.id, 'category_id': self.env['advance.donation.category'].create(
                {'name': 'ADR Cat'}).id, 'contract_type': 'product', 'product_id': self.product.id,
            'amount_percentage': 100, 'total_no_of_product': 1})
        with self.assertRaisesRegex(UserError, 'already used'):
            order.refund()
        self.assertEqual((order.state, receipt.state), ('paid', 'paid'))

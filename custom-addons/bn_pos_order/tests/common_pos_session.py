from odoo.tests import TransactionCase


class PosSessionCase(TransactionCase):
    """A counter with a cash and a bank method, an open session, and orders
    made as the POS saves them (order, payments, paid)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        Journal = env['account.journal']
        cls.cash_journal = Journal.create({'name': 'PSC Cash', 'code': 'PSCC', 'type': 'cash'})
        cls.bank_journal = Journal.create({'name': 'PSC Bank', 'code': 'PSCB', 'type': 'bank'})
        Method = env['pos.payment.method']
        cls.cash = Method.create({'name': 'PSC Cash', 'journal_id': cls.cash_journal.id})
        cls.bank = Method.create({'name': 'PSC Bank', 'journal_id': cls.bank_journal.id})
        cls.config = env['pos.config'].create({
            'name': 'PSC Counter', 'payment_method_ids': [(6, 0, (cls.cash | cls.bank).ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.partner = env['res.partner'].create({'name': 'PSC Donor'})
        cls.product = env['product.product'].create({
            'name': 'PSC Donation', 'detailed_type': 'service', 'available_in_pos': True, 'taxes_id': [(5,)]})

    def _order(self, payments, product=None, lines=None):
        """``payments``: [(method, amount)]; ``lines``: [(product, amount)]."""
        lines = lines or [(product or self.product, sum(amount for _method, amount in payments))]
        total = sum(amount for _product, amount in lines)
        order = self.env['pos.order'].create({
            'session_id': self.session.id, 'partner_id': self.partner.id,
            'amount_tax': 0, 'amount_total': total, 'amount_paid': 0, 'amount_return': 0,
            'lines': [(0, 0, {'product_id': p.id, 'qty': 1, 'price_unit': amount,
                              'price_subtotal': amount, 'price_subtotal_incl': amount}) for p, amount in lines]})
        for method, amount in payments:
            order.add_payment({'pos_order_id': order.id, 'amount': amount, 'payment_method_id': method.id})
        order.action_pos_order_paid()
        return order

    def _refund(self, order, method=None):
        """Refund requested at the counter, approved by the CFO and paid back."""
        refund = self.env['pos.order'].browse(order.refund()['res_id'])
        refund.add_payment({'pos_order_id': refund.id, 'amount': refund.amount_total,
                            'payment_method_id': (method or self.cash).id})
        refund.action_pos_order_paid()
        return refund

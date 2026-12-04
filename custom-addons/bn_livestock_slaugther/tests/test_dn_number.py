from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDnNumber(TransactionCase):
    """The DN # stored on a POS order (Source Document, DN Number) and on its
    livestock records ends with the order's receipt number, also when the
    order was saved before it was paid: never with 0000."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        journal = env['account.journal'].create({'name': 'DN Cash', 'code': 'DNCS', 'type': 'cash'})
        cls.cash = env['pos.payment.method'].create({'name': 'DN Cash', 'journal_id': journal.id})
        plan = env['account.analytic.plan'].create({'name': 'DN Locations'})
        branch = env['account.analytic.account'].create({'name': 'DN Branch', 'code': 'FSB', 'plan_id': plan.id})
        cls.config = env['pos.config'].create({'name': 'DN Counter', 'counter': 1, 'analytic_account_id': branch.id,
                                               'payment_method_ids': [(6, 0, cls.cash.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.donation = env['product.product'].create({'name': 'DN Donation', 'detailed_type': 'service',
                                                      'available_in_pos': True, 'taxes_id': [(5,)]})
        cls.goat = env['product.product'].create({'name': 'DN Goat', 'detailed_type': 'service',
                                                  'available_in_pos': True, 'taxes_id': [(5,)]})
        cls.goat.product_tmpl_id.is_livestock = True

    def _ui(self, n, product, paid=True, date='2026-12-03 11:00:00'):
        """An order as the POS sends it (paid, or saved before it is paid)."""
        line = {'product_id': product.id, 'qty': 1, 'price_unit': 18000, 'price_subtotal': 18000,
                'price_subtotal_incl': 18000, 'discount': 0, 'tax_ids': [[6, 0, []]]}
        return {'id': 'dn-%s' % n, 'to_invoice': False, 'data': {
            'name': 'Order 36781-001-%04d' % n, 'uid': '36781-001-%04d' % n, 'sequence_number': n,
            'amount_paid': 18000 if paid else 0, 'amount_total': 18000, 'amount_tax': 0, 'amount_return': 0,
            'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id, 'partner_id': False,
            'user_id': self.env.uid, 'creation_date': date, 'date_order': date, 'fiscal_position_id': False,
            'lines': [[0, 0, line]],
            'statement_ids': [[0, 0, {'name': date, 'payment_method_id': self.cash.id, 'amount': 18000}]] if paid else []}}

    def _save(self, ui, draft=False):
        return self.env['pos.order'].browse(self.env['pos.order'].create_from_ui([ui], draft=draft)[0]['id'])

    def _pay_in_backend(self, order):
        order.add_payment({'pos_order_id': order.id, 'amount': order.amount_total, 'payment_method_id': self.cash.id})
        order.action_pos_order_paid()

    def _assert_numbered(self, order):
        dn = 'FSB-C1-2026-%s' % order.pos_order_seq
        self.assertTrue(order.pos_order_seq)
        self.assertEqual((order.source_document, order.dn_number), (dn, dn))
        return dn

    def test_paid_at_once(self):
        self._assert_numbered(self._save(self._ui(1, self.donation)))

    def test_saved_before_it_is_paid(self):
        """How FSB-C1-2026-0000 came: the order saved, then paid."""
        order = self._save(self._ui(2, self.donation, paid=False), draft=True)
        self.assertEqual(order.state, 'draft')
        self.assertFalse(order.dn_number or order.source_document, 'no DN # before it has a number')
        self._pay_in_backend(order)
        self._assert_numbered(order)
        # paid again from the POS (the draft synced with its payment)
        order2 = self._save(self._ui(3, self.donation, paid=False), draft=True)
        order2 = self._save(self._ui(3, self.donation))
        self._assert_numbered(order2)

    def test_livestock_order_saved_before_it_is_paid(self):
        order = self._save(self._ui(4, self.goat, paid=False), draft=True)
        self._pay_in_backend(order)
        dn = self._assert_numbered(order)
        records = self.env['livestock.slaugther'].search([('pos_order_id', '=', order.id)])
        self.assertTrue(records)
        self.assertEqual(set(records.mapped('ref')), {dn})

    def test_numbers_continue_all_year(self):
        """One counter, several days: 1, 2, 3 (yearly, not daily)."""
        orders = [self._save(self._ui(10 + i, self.donation, date=date))
                  for i, date in enumerate(('2026-12-01 09:00:00', '2026-12-02 09:00:00', '2026-12-03 09:00:00'))]
        seqs = [int(order.pos_order_seq) for order in orders]
        self.assertEqual(seqs, list(range(seqs[0], seqs[0] + 3)))

    def test_repair_of_orders_stored_with_0000(self):
        order = self._save(self._ui(5, self.goat))
        dn = self._assert_numbered(order)
        placeholder = 'FSB-C1-2026-0000'
        records = self.env['livestock.slaugther'].search([('pos_order_id', '=', order.id)])
        order.write({'source_document': placeholder, 'dn_number': placeholder})
        records.write({'ref': placeholder})
        # another order's DN # is not touched (an order whose Source Document is its own document)
        other = self._save(self._ui(6, self.donation))
        other.source_document = 'DHS/2026/0001'
        repaired = self.env['pos.order']._repair_dn_placeholders()
        self.assertIn(order, repaired)
        self.assertNotIn(other, repaired)
        self.assertEqual((order.source_document, order.dn_number), (dn, dn))
        self.assertEqual(set(records.mapped('ref')), {dn})
        self.assertEqual(other.source_document, 'DHS/2026/0001')
        self.assertFalse(self.env['pos.order']._repair_dn_placeholders() & order, 'once')

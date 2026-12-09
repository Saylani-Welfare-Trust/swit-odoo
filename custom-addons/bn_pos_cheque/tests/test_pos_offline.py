"""POS Cheques, also offline: the POS keeps this shop's open cheques; a
"Settle Order" return is always kept when it reaches the server (a second
settle gets a note instead of an error that would leave it stuck on the POS);
a re-deposit made offline is applied once."""
from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class TestPosChequeOffline(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env, ref = cls.env, cls.env.ref
        cls.bank = env['account.journal'].search([('type', '=', 'bank')], limit=1)
        cls.donor = env['res.partner'].create({'name': 'Offline Cheque Donor'})
        cls.product = env['product.product'].create({
            'name': 'Offline Cheque Donation', 'detailed_type': 'service', 'available_in_pos': True,
            'list_price': 1000, 'taxes_id': [(5,)]})
        journal = env['account.journal'].create({'name': 'Chq Cash', 'code': 'CQC', 'type': 'cash'})
        cls.cash = env['pos.payment.method'].create({'name': 'Chq Cash', 'journal_id': journal.id})
        cls.config = env['pos.config'].create({'name': 'Cheque Counter', 'payment_method_ids': [(6, 0, cls.cash.ids)]})
        journal2 = env['account.journal'].create({'name': 'Chq Cash 2', 'code': 'CQD', 'type': 'cash'})
        cash2 = env['pos.payment.method'].create({'name': 'Chq Cash 2', 'journal_id': journal2.id})
        cls.other_config = env['pos.config'].create({'name': 'Other Counter', 'payment_method_ids': [(6, 0, cash2.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.other_session = env['pos.session'].create({'config_id': cls.other_config.id, 'user_id': env.uid})
        cls.cashier = env['res.users'].create({
            'name': 'Offline Cheque Cashier', 'login': 'chq_off_cashier', 'all_nodes': True,
            'groups_id': [(6, 0, [ref('base.group_user').id, ref('point_of_sale.group_pos_user').id,
                                  ref('bn_pos_cheque.pos_cheque_pos_action_group').id])]})
        cls.plain = env['res.users'].create({
            'name': 'Offline Cheque Plain', 'login': 'chq_off_plain', 'all_nodes': True,
            'groups_id': [(6, 0, [ref('base.group_user').id, ref('point_of_sale.group_pos_user').id])]})
        env.user.groups_id |= ref('bn_pos_cheque.pos_cheque_pos_action_group')
        cls.n = 0

    def _order(self, cheque_state='draft', session=None, bounces=1):
        type(self).n += 1
        cheque = self.env['pos.cheque'].create({'name': 'CHQ-O%d' % self.n, 'bank_id': self.bank.id})
        order = self.env['pos.order'].create({
            'name': 'CHQ Off %d' % self.n, 'session_id': (session or self.session).id, 'partner_id': self.donor.id,
            'pos_cheque_id': cheque.id, 'cheque_number': cheque.name, 'bank_name': 'HBL',
            'pos_reference': 'Order 7-7-%04d' % self.n,
            'amount_total': 1000, 'amount_tax': 0, 'amount_paid': 1000, 'amount_return': 0, 'state': 'paid',
            'lines': [(0, 0, {'product_id': self.product.id, 'qty': 1, 'price_unit': 1000,
                              'price_subtotal': 1000, 'price_subtotal_incl': 1000})]})
        cheque.write({'pos_order_id': order.id, 'state': cheque_state,
                      'bounce_count': bounces if cheque_state == 'bounce' else 0})
        return order

    def _settle(self, cheque_order):
        """The "Settle Order" return as the POS sends it, online or later from offline."""
        type(self).n += 1
        uid = '90005-001-%04d' % self.n
        date = fields.Datetime.to_string(fields.Datetime.now())
        line = {'product_id': self.product.id, 'qty': -1, 'price_unit': 1000, 'price_subtotal': -1000,
                'price_subtotal_incl': -1000, 'discount': 0, 'tax_ids': [[6, 0, []]]}
        ui = {'id': uid, 'to_invoice': False, 'data': {
            'name': 'Order %s' % uid, 'uid': uid, 'sequence_number': 1,
            'amount_paid': -1000, 'amount_total': -1000, 'amount_tax': 0, 'amount_return': 0,
            'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
            'partner_id': self.donor.id, 'user_id': self.env.uid, 'creation_date': date, 'date_order': date,
            'fiscal_position_id': False, 'lines': [[0, 0, line]],
            'pos_cheque_order_id': cheque_order.id, 'cheque_number': cheque_order.cheque_number,
            'bank_name': cheque_order.bank_name,
            'statement_ids': [[0, 0, {'name': date, 'payment_method_id': self.cash.id, 'amount': -1000}]]}}
        self.env['pos.order'].create_from_ui([ui])
        return self.env['pos.order'].search([('pos_reference', '=', 'Order %s' % uid)])

    def _notes(self, record):
        record.invalidate_recordset(['message_ids'])
        return ' '.join(str(body) for body in record.message_ids.mapped('body'))

    # -- what the POS keeps -------------------------------------------------

    def test_kept_open_cheques_of_this_shop(self):
        pending, bounced = self._order('draft'), self._order('bounce')
        cleared, elsewhere = self._order('clear'), self._order('bounce', session=self.other_session)
        data = self.env['pos.order'].with_user(self.cashier).bn_pos_cheque_orders(self.config.id, self.session.id)
        kept = {o['id']: o for o in data['orders']}
        self.assertEqual(set(kept) & {pending.id, bounced.id, cleared.id, elsewhere.id}, {pending.id, bounced.id})
        entry = kept[bounced.id]
        self.assertEqual((entry['state'], entry['status'], entry['cheque_number'], entry['bank_name']),
                         ('bounce', 'Bounce', bounced.cheque_number, 'HBL'))
        self.assertEqual(entry['lines'], [{'product_id': self.product.id, 'qty': 1.0, 'price_subtotal_incl': 1000.0}])
        self.assertIn(self.donor.id, [p['id'] for p in data['partners']])
        blocked = {b['id']: b['reason'] for b in data['blocked']}
        self.assertIn(pending.id, blocked)
        self.assertIn('not cleared yet', blocked[pending.id])
        self.assertNotIn(cleared.id, blocked)

    def test_access(self):
        with self.assertRaises(AccessError):
            self.env['pos.order'].with_user(self.plain).bn_pos_cheque_orders(self.config.id)

    # -- settle -----------------------------------------------------------------

    def test_settle_gives_the_cheque_back(self):
        order = self._order('bounce', bounces=4)
        ret = self._settle(order)
        self.assertEqual(ret.state, 'paid')
        self.assertEqual(order.pos_cheque_id.state, 'cancel')
        self.assertNotIn('given back twice', self._notes(order.pos_cheque_id))
        self.assertFalse(ret.note)

    @mute_logger('odoo.addons.bn_pos_cheque.models.pos_order')
    def test_settled_twice_keeps_the_return_with_a_note(self):
        """Two counters settled the same cheque offline: before, the second
        return was refused, so it stayed on the POS and could never sync."""
        order = self._order('bounce', bounces=4)
        first = self._settle(order)
        second = self._settle(order)
        self.assertTrue(second)
        self.assertEqual(second.state, 'paid')
        self.assertEqual(order.pos_cheque_id.state, 'cancel')
        for notes in (self._notes(order.pos_cheque_id), second.note):
            self.assertIn('given back twice', notes)
            self.assertIn(first.name, notes)

    @mute_logger('odoo.addons.bn_pos_cheque.models.pos_order')
    def test_settle_of_a_pending_cheque_keeps_the_return_with_a_note(self):
        order = self._order('draft')
        ret = self._settle(order)
        self.assertEqual(ret.state, 'paid')
        self.assertEqual(order.pos_cheque_id.state, 'draft')
        self.assertIn('given back twice', self._notes(order.pos_cheque_id))

    # -- re-deposit -------------------------------------------------------------

    def test_redeposit_sent_twice_applied_once(self):
        order = self._order('bounce')
        Order = self.env['pos.order'].with_user(self.cashier)
        self.assertEqual(Order.redeposite_cheque(order.id, self.config.id, 'RD-1'), {'status': 'success'})
        self.assertEqual(order.pos_cheque_id.state, 'draft')
        self.assertEqual(Order.redeposite_cheque(order.id, self.config.id, 'RD-1'), {'status': 'success', 'already': True})
        self.assertEqual(order.pos_cheque_id.pos_redeposit_refs, 'RD-1')
        self.assertIn('RD-1', self._notes(order.pos_cheque_id))

    def test_redeposit_of_a_cheque_changed_meanwhile_says_why(self):
        order = self._order('bounce')
        order.pos_cheque_id.state = 'clear'
        result = self.env['pos.order'].with_user(self.cashier).redeposite_cheque(order.id, self.config.id, 'RD-2')
        self.assertEqual(result['status'], 'error')
        self.assertTrue(result['body'])
        self.assertEqual(order.pos_cheque_id.state, 'clear')

    def test_redeposit_online_still_raises(self):
        order = self._order('draft')
        with self.assertRaises(Exception):
            self.env['pos.order'].with_user(self.cashier).redeposite_cheque(order.id, self.config.id)

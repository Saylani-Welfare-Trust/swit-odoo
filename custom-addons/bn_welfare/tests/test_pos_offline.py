from odoo import fields
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class TestWelfarePosOffline(TransactionCase):
    """Welfare Pay and Return at the POS, also offline: the POS keeps the
    cashier's requests, and the server applies the payment / return when it
    receives the paid order (once)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env, ref = cls.env, cls.env.ref
        cls.donee = env['res.partner'].create({'name': 'WFP Donee'})
        cls.product = env['product.product'].create({'name': 'WFP Ration', 'list_price': 100})
        cls.product.product_tmpl_id.is_welfare = True
        cls.cash = ref('bn_welfare.disbursement_category_Cash')
        journal = env['account.journal'].create({'name': 'WFP Cash', 'code': 'WFPC', 'type': 'cash'})
        cls.cash_method = env['pos.payment.method'].create({'name': 'Cash WFP', 'journal_id': journal.id})
        # a fresh database has no cash journal to default to: set the one returns are booked in
        env.company.welfare_return_journal_id = journal
        cls.config = env['pos.config'].create({'name': 'WFP Counter', 'payment_method_ids': [(6, 0, cls.cash_method.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.pay_product = env['product.product'].create({
            'name': 'WFP Payment', 'detailed_type': 'service', 'available_in_pos': True, 'taxes_id': [(5,)]})

        def user(login, *groups):
            return env['res.users'].create({'name': login, 'login': login, 'all_nodes': True, 'groups_id': [
                (6, 0, [ref('base.group_user').id, ref('point_of_sale.group_pos_user').id] + [ref(g).id for g in groups])]})
        cls.cashier = user('wfp_cashier', 'bn_welfare.welfare_pos_action_group')
        cls.no_pos = user('wfp_none')
        cls.n = 0

    def _request(self, state, order_type='one_time', line_state='draft', payment_type='self', recurring=False):
        welfare = self.env['welfare'].create({'donee_id': self.donee.id, 'order_type': order_type})
        vals = {'welfare_id': welfare.id, 'product_id': self.product.id, 'quantity': 1,
                'disbursement_category_id': self.cash.id, 'collection_point': 'branch',
                'collection_date': fields.Date.today(), 'payment_type': payment_type}
        if recurring:
            line = self.env['welfare.recurring.line'].create(dict(vals, amount=300))
        else:
            line = self.env['welfare.line'].create(dict(vals, amount=300))
        line.write({'state': line_state})
        welfare.write({'state': state})
        return welfare, line

    def _send(self, amount, extra_data, program=None):
        """A paid order as the POS sends it, online or later from offline
        (its line tagged with the request's program, unless ``program`` is given)."""
        type(self).n += 1
        uid = '90003-001-%04d' % self.n
        date = fields.Datetime.to_string(fields.Datetime.now())
        line = {'product_id': self.pay_product.id, 'qty': 1, 'price_unit': amount, 'price_subtotal': amount,
                'price_subtotal_incl': amount, 'discount': 0, 'tax_ids': [[6, 0, []]],
                'bn_program': next(iter(extra_data or {}), False) if program is None else program}
        ui = {'id': uid, 'to_invoice': False, 'data': {
            'name': 'Order %s' % uid, 'uid': uid, 'sequence_number': 1,
            'amount_paid': amount, 'amount_total': amount, 'amount_tax': 0, 'amount_return': 0,
            'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
            'partner_id': self.donee.id, 'user_id': self.env.uid, 'creation_date': date, 'date_order': date,
            'fiscal_position_id': False, 'lines': [[0, 0, line]], 'extra_data': extra_data,
            'statement_ids': [[0, 0, {'name': date, 'payment_method_id': self.cash_method.id, 'amount': amount}]]}}
        Order = self.env['pos.order']
        return Order.browse(Order.create_from_ui([ui])[0]['id']), ui

    def _pay(self, welfare, lines, recurring=False, **extra):
        key = 'recurring_line_ids' if recurring else 'welfare_line_ids'
        return {'welfare': dict({'record_number': welfare.name, 'welfare_id': welfare.id, 'is_welfare_order': True,
                                 'is_recurring': recurring, 'disbursement_status': 'pending',
                                 key: [{'id': line.id, 'amount': 300} for line in lines]}, **extra)}

    def _return(self, welfare, lines, recurring=False):
        return {'welfare_return': {
            'record_number': welfare.name, 'return_type': 'recurring' if recurring else 'one_time', 'status': 'pending',
            'line_model': 'welfare.recurring.line' if recurring else 'welfare.line',
            'line_ids': [{'id': line.id, 'amount': 300} for line in lines]}}

    def _notes(self, welfare):
        welfare.invalidate_recordset(['message_ids'])
        return [str(body) for body in welfare.message_ids.mapped('body')]

    # -- what the POS keeps -------------------------------------------------

    def test_requests_kept_on_the_pos(self):
        approved, line = self._request('approve')
        recurring, rline = self._request('recurring', 'recurring', recurring=True)
        marfat, mline = self._request('disbursed', line_state='pending', payment_type='assigned_officer')
        draft, _line = self._request('draft')
        Welfare = self.env['welfare']
        # no Welfare POS right: an empty answer, no access error logged on each POS load
        self.assertEqual(Welfare.with_user(self.no_pos).bn_pos_wf_requests(self.session.id),
                         {'no_access': True, 'requests': [], 'partners': []})
        data = Welfare.with_user(self.cashier).bn_pos_wf_requests(self.session.id)
        kept = {r['id']: r for r in data['requests']}
        self.assertIn(approved.id, kept)
        self.assertIn(recurring.id, kept)
        self.assertIn(marfat.id, kept, 'a Marfat line to take back')
        self.assertNotIn(draft.id, kept)
        self.assertEqual([l['id'] for l in kept[approved.id]['lines']], line.ids)
        self.assertEqual(kept[approved.id]['lines'][0]['amount'], line.total_amount)
        self.assertEqual([l['id'] for l in kept[recurring.id]['recurring_lines']], rline.ids)
        self.assertEqual(kept[marfat.id]['lines'][0]['state'], 'pending')
        self.assertIn(self.donee.id, [p['id'] for p in data['partners']])
        # one request by its number or old system id, whatever its state
        draft.old_system_id = 'OLD-WFP-1'
        one = Welfare.with_user(self.cashier).bn_pos_wf_request(' OLD-WFP-1 ', self.session.id)
        self.assertEqual([r['id'] for r in one['requests']], draft.ids)

    # -- pay ----------------------------------------------------------------

    def test_pay_one_time_and_recurring(self):
        welfare, line = self._request('approve')
        order, ui = self._send(-line.total_amount, self._pay(welfare, line))
        self.assertEqual(order.state, 'paid')
        self.assertEqual(line.state, 'disbursed')
        # the same order sent again (sync retried) is skipped
        self.assertEqual(self.env['pos.order'].create_from_ui([ui]), [])
        recurring, rline = self._request('recurring', 'recurring', recurring=True)
        self._send(-300, self._pay(recurring, rline, recurring=True))
        self.assertEqual(rline.state, 'disbursed')

    def test_pay_twice_keeps_the_order(self):
        welfare, line = self._request('approve')
        self._send(-line.total_amount, self._pay(welfare, line))
        second, _ui = self._send(-line.total_amount, self._pay(welfare, line))
        self.assertEqual(second.state, 'paid', 'the money paid out is kept')
        self.assertTrue(any('already paid' in note and second.name in note for note in self._notes(welfare)))

    @mute_logger('odoo.addons.bn_welfare.models.pos_order')
    def test_pay_not_approved_keeps_the_order(self):
        welfare, line = self._request('hod_approve')
        order, _ui = self._send(-line.total_amount, self._pay(welfare, line))
        self.assertEqual(order.state, 'paid')
        self.assertEqual(line.state, 'draft')
        self.assertTrue(any('could not be applied' in note for note in self._notes(welfare)))

    def test_deleted_hod_line_cancelled(self):
        welfare, line = self._request('approve')
        hod = line.copy({'is_hod': True})
        self._send(-line.total_amount, self._pay(welfare, line, removed_hod_line_ids=hod.ids))
        self.assertEqual(line.state, 'disbursed')
        self.assertEqual(hod.state, 'cancel')

    @mute_logger('odoo.addons.bn_pos_custom_action.models.pos_order')
    def test_pay_wrong_amount_or_no_line_not_applied(self):
        """Paid out more or less than the request's lines, or the welfare
        lines deleted on the POS: the request is not touched."""
        for case in ('more', 'less', 'no_line'):
            with self.subTest(case=case):
                welfare, line = self._request('approve')
                amount = {'more': -line.total_amount - 1, 'less': -line.total_amount + 1,
                          'no_line': -line.total_amount}[case]
                # no_line: the order's line is another donation, not the welfare one
                order, _ui = self._send(amount, self._pay(welfare, line), program=False if case == 'no_line' else None)
                self.assertEqual(order.state, 'paid')
                self.assertEqual(line.state, 'draft')
                self.assertTrue(order.bn_program_issue)
                self.assertTrue(any('was not applied' in note for note in self._notes(welfare)))

    # -- return -------------------------------------------------------------

    def test_return_recurring(self):
        welfare, line = self._request('recurring', 'recurring', line_state='pending',
                                      payment_type='assigned_officer', recurring=True)
        self._send(300, self._return(welfare, line, recurring=True))
        self.assertEqual(line.state, 'return')
        self.assertEqual(welfare.state, 'return')
        # the money that came back is booked, as for a one-time return
        receipt = line.return_bill_id
        self.assertEqual(receipt.state, 'posted')
        self.assertEqual(receipt.ref, 'WELFARE-RETURN-%s' % welfare.name)
        self.assertAlmostEqual(sum(receipt.line_ids.mapped('debit')), line.amount)
        self.assertEqual(receipt.journal_id, welfare.env.company._get_welfare_return_journal())
        second, _ui = self._send(300, self._return(welfare, line, recurring=True))
        self.assertEqual(second.state, 'paid')
        self.assertTrue(any('not pending' in note and second.name in note for note in self._notes(welfare)))

    @mute_logger('odoo.addons.bn_welfare.models.pos_order')
    def test_unknown_request_keeps_the_order(self):
        order, _ui = self._send(-300, {'welfare': {'record_number': 'WF/NONE', 'is_welfare_order': True,
                                                     'welfare_line_ids': [{'id': 999999999}]}})
        self.assertEqual(order.state, 'paid')

    def test_copy_gets_its_own_number(self):
        """The POS finds a request by its number: a copy must not share it."""
        welfare, _line = self._request('approve')
        welfare.old_system_id = '778899'
        copy = welfare.copy()
        self.assertNotEqual(copy.name, welfare.name)
        self.assertNotIn(copy.name, ('NEW', 'New', False))
        self.assertFalse(copy.old_system_id)
        found = self.env['welfare'].with_user(self.cashier).bn_pos_wf_request(welfare.name)['requests']
        self.assertEqual([r['id'] for r in found], [welfare.id])

    # -- cheque cancelled before deposit ------------------------------------

    def test_cancelled_cheque_lines_to_be_paid_again(self):
        welfare, line = self._request('approve')
        order, _ui = self._send(-line.total_amount, self._pay(welfare, line))
        self.assertEqual(line.state, 'disbursed')
        cheque = self.env['pos.cheque'].create({
            'name': 'WFP-CHQ-1', 'source_model': 'welfare', 'source_record_id': welfare.id,
            'welfare_line_ids': [(6, 0, line.ids)]})
        order.pos_cheque_id = cheque
        order._bn_reverse_programs('Cheque torn')
        self.assertEqual(line.state, 'draft')
        self.assertNotEqual(welfare.state, 'disbursed')
        self.assertTrue(any('Cheque torn' in note for note in self._notes(welfare)))

    def test_cancelled_cheque_keeps_a_made_delivery(self):
        """A line whose delivery was made goes back to Delivery Created (the
        scheduled action would else make a second delivery)."""
        welfare, line = self._request('approve', line_state='delivered')
        picking_type = self.env.ref('stock.picking_type_out')
        self.env['stock.picking'].create({
            'picking_type_id': picking_type.id, 'welfare_line_id': line.id,
            'location_id': picking_type.default_location_src_id.id,
            'location_dest_id': self.env.ref('stock.stock_location_customers').id})
        order, _ui = self._send(-line.total_amount, self._pay(welfare, line))
        self.assertEqual(line.state, 'disbursed')
        cheque = self.env['pos.cheque'].create({
            'name': 'WFP-CHQ-2', 'source_model': 'welfare', 'source_record_id': welfare.id,
            'welfare_line_ids': [(6, 0, line.ids)]})
        order.pos_cheque_id = cheque
        order._bn_reverse_programs('Cheque torn')
        self.assertEqual(line.state, 'delivered')

    # -- refund from the backend --------------------------------------------

    def test_cash_welfare_payment_not_refunded(self):
        """Welfare money paid out in cash is taken back with Welfare Return, never by a refund."""
        from odoo.exceptions import UserError
        welfare, line = self._request('approve')
        order, _ui = self._send(-line.total_amount, self._pay(welfare, line))
        with self.assertRaisesRegex(UserError, 'Welfare Return'):
            order.refund()
        self.assertEqual((order.state, line.state), ('paid', 'disbursed'), 'nothing changed')

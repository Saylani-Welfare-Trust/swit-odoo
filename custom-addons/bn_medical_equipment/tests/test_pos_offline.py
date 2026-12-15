from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class TestMedicalEquipmentPosOffline(TransactionCase):
    """Security deposit and settlement of a Medical Equipment request taken at
    the POS, also offline: the POS keeps the cashier's requests, and the server
    applies the payment when it receives the paid order (once)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env, ref = cls.env, cls.env.ref
        product = env['product.product'].create({
            'name': 'MEP Chair', 'detailed_type': 'product', 'tracking': 'serial', 'is_medical_equipment': True})
        cls.product = product
        cls.category = env['medical.equipment.category'].create(
            {'name': 'MEP Chair', 'product_id': product.id, 'security_deposit': 1000})
        cls.donee = env['res.partner'].create({'name': 'MEP Patient'})
        journal = env['account.journal'].create({'name': 'MEP Cash', 'code': 'MEPC', 'type': 'cash'})
        cls.cash_method = env['pos.payment.method'].create({'name': 'Cash MEP', 'journal_id': journal.id})
        cls.config = env['pos.config'].create({'name': 'MEP Counter', 'payment_method_ids': [(6, 0, cls.cash_method.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.pay_product = env['product.product'].create({
            'name': 'MEP Payment', 'detailed_type': 'service', 'available_in_pos': True, 'taxes_id': [(5,)]})

        def user(login, *groups):
            return env['res.users'].create({'name': login, 'login': login, 'all_nodes': True, 'groups_id': [
                (6, 0, [ref('base.group_user').id, ref('point_of_sale.group_pos_user').id]
                 + [ref('bn_medical_equipment.medical_equipment_%s_group' % g).id for g in groups])]})
        cls.cashier = user('mep_cashier', 'pos_action', 'pos_security_deposit_action', 'pos_settle_action')
        cls.sd_cashier = user('mep_sd', 'pos_action', 'pos_security_deposit_action')
        cls.no_pos = user('mep_none')
        cls.n = 0

    def _lines(self):
        type(self).n += 1
        lot = self.env['stock.lot'].create({'name': 'MEP-%d' % self.n, 'product_id': self.product.id,
                                            'company_id': self.env.company.id})
        return [(0, 0, {'medical_equipment_category_id': self.category.id, 'lot_ids': [(6, 0, lot.ids)]})]

    def _request(self, state):
        rec = self.env['medical.equipment'].create({
            'donee_id': self.donee.id, 'actual_amount': 1000, 'medical_equipment_line_ids': self._lines()})
        rec.write({'state': state})
        return rec

    def _send(self, amount, me_data, extra_lines=(), source=False, product=None, program='medical_equipment'):
        """A paid order as the POS sends it, online or later from offline."""
        type(self).n += 1
        uid = '90002-001-%04d' % self.n
        date = fields.Datetime.to_string(fields.Datetime.now())
        # the line the POS Action adds, tagged with its program
        line = {'product_id': (product or self.pay_product).id, 'qty': 1, 'price_unit': amount, 'price_subtotal': amount,
                'price_subtotal_incl': amount, 'discount': 0, 'tax_ids': [[6, 0, []]], 'bn_program': program}
        ui = {'id': uid, 'to_invoice': False, 'data': {
            'name': 'Order %s' % uid, 'uid': uid, 'sequence_number': 1,
            'amount_paid': amount, 'amount_total': amount, 'amount_tax': 0, 'amount_return': 0,
            'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
            'partner_id': self.donee.id, 'user_id': self.env.uid, 'creation_date': date, 'date_order': date,
            'fiscal_position_id': False, 'lines': [[0, 0, line]] + [[0, 0, l] for l in extra_lines],
            'source_document': source,
            'extra_data': {'medical_equipment': me_data},
            'statement_ids': [[0, 0, {'name': date, 'payment_method_id': self.cash_method.id, 'amount': amount}]]}}
        Order = self.env['pos.order']
        return Order.browse(Order.create_from_ui([ui])[0]['id']), ui

    def _sd(self, request):
        return {'medical_equipment_request_no': request.name, 'medical_equipment_id': request.id,
                'amount': request.total_amount, 'security_desposit': True}

    def _settle(self, request):
        return {'equipment_id': request.id, 'record_number': request.name}

    def _notes(self, request):
        request.invalidate_recordset(['message_ids'])
        return [str(body) for body in request.message_ids.mapped('body')]

    # -- what the POS keeps -------------------------------------------------

    def test_requests_kept_on_the_pos(self):
        approved, received, draft = self._request('cfo_approval'), self._request('sd_received'), self._request('draft')
        Equipment = self.env['medical.equipment']
        # no Medical Equipment POS right: an empty answer, no access error logged on each POS load
        self.assertEqual(Equipment.with_user(self.no_pos).bn_pos_me_requests(self.session.id),
                         {'no_access': True, 'requests': [], 'partners': []})
        data = Equipment.with_user(self.cashier).bn_pos_me_requests(self.session.id)
        ids = [r['id'] for r in data['requests']]
        self.assertIn(approved.id, ids)
        self.assertIn(received.id, ids)
        self.assertNotIn(draft.id, ids)
        entry = next(r for r in data['requests'] if r['id'] == approved.id)
        self.assertEqual(entry['total_amount'], approved.total_amount)
        self.assertEqual(len(entry['lines']), 1)
        self.assertIn(self.donee.id, [p['id'] for p in data['partners']])
        # security deposit only: no requests to settle
        ids = [r['id'] for r in Equipment.with_user(self.sd_cashier).bn_pos_me_requests(self.session.id)['requests']]
        self.assertIn(approved.id, ids)
        self.assertNotIn(received.id, ids)
        # one request by its number, whatever its state
        one = Equipment.with_user(self.cashier).bn_pos_me_request(' %s ' % draft.name, self.session.id)
        self.assertEqual([r['id'] for r in one['requests']], [draft.id])

    # -- security deposit ---------------------------------------------------

    def test_security_deposit_applied(self):
        request = self._request('cfo_approval')
        order, ui = self._send(request.total_amount, self._sd(request))
        self.assertEqual(order.state, 'paid')
        deposit = request.sd_slip_id
        self.assertTrue(deposit)
        self.assertEqual((deposit.state, deposit.amount), ('paid', request.total_amount))
        self.assertEqual(request.state, 'sd_received')
        # the same order sent again (sync retried) is skipped
        self.assertEqual(self.env['pos.order'].create_from_ui([ui]), [])
        self.assertEqual(self.env['medical.security.deposit'].search_count([('medical_equipment_id', '=', request.id)]), 1)

    def test_security_deposit_by_number_only(self):
        """An order saved offline finds its request by number too."""
        request = self._request('cfo_approval')
        me = dict(self._sd(request), medical_equipment_id=False)
        self._send(request.total_amount, me)
        self.assertEqual(request.state, 'sd_received')

    def test_security_deposit_twice(self):
        request = self._request('cfo_approval')
        self._send(request.total_amount, self._sd(request))
        second, _ui = self._send(request.total_amount, self._sd(request))
        self.assertEqual(second.state, 'paid', 'the money taken is kept')
        self.assertEqual(self.env['medical.security.deposit'].search_count([('medical_equipment_id', '=', request.id)]), 1)
        self.assertTrue(any('received again' in note and second.name in note for note in self._notes(request)))

    def test_security_deposit_wrong_state(self):
        request = self._request('draft')
        order, _ui = self._send(1000, self._sd(request))
        self.assertEqual(order.state, 'paid')
        self.assertFalse(request.sd_slip_id)
        self.assertTrue(any('was not recorded' in note for note in self._notes(request)))

    # -- settle -------------------------------------------------------------

    def test_settle(self):
        received, refund, donate = self._request('sd_received'), self._request('refund'), self._request('donate')
        donate.remaining_amount = 300
        # the equipment paid; the deposit given back; the remaining amount donated (money out)
        for request, amount in ((received, received.total_amount), (refund, -refund.total_amount), (donate, -300)):
            self._send(amount, self._settle(request))
        self.assertEqual(received.state, 'payment_received')
        self.assertEqual(refund.state, 'payment_return')
        self.assertEqual(donate.remaining_amount, 0)

    def test_settle_twice(self):
        request = self._request('sd_received')
        self._send(request.total_amount, self._settle(request))
        second, _ui = self._send(request.total_amount, self._settle(request))
        self.assertEqual(request.state, 'payment_received')
        self.assertTrue(any('settled this request again' in note and second.name in note
                            for note in self._notes(request)))

    @mute_logger('odoo.addons.bn_medical_equipment.models.pos_order')
    def test_unknown_request_keeps_the_order(self):
        order, _ui = self._send(500, {'equipment_id': 999999999, 'record_number': 'ME/NONE'})
        self.assertEqual(order.state, 'paid')
        order, _ui = self._send(500, {'medical_equipment_request_no': 'ME/NONE', 'security_desposit': True})
        self.assertEqual(order.state, 'paid')

    def test_duplicated_request_gets_its_own_number(self):
        request = self._request('draft')
        copy = request.copy({'actual_amount': 1000, 'medical_equipment_line_ids': self._lines()})
        self.assertNotEqual(copy.name, request.name, 'the POS finds a request by its number')
        paid = self._request('cfo_approval')
        self._send(paid.total_amount, self._sd(paid))
        self.assertTrue(paid.sd_slip_id)
        self.assertFalse(paid.copy({'actual_amount': 1000, 'medical_equipment_line_ids': self._lines()}).sd_slip_id, 'a copy has not paid its deposit')

    # -- fixes: deposit when approved, served-at branch, stock moved once ----

    def test_security_deposit_when_approved(self):
        """A request already Approved (past Approval 2) still takes its deposit at the POS."""
        request = self._request('approved')
        data = self.env['medical.equipment'].with_user(self.sd_cashier).bn_pos_me_requests(self.session.id)
        entry = next(r for r in data['requests'] if r['id'] == request.id)
        self.assertTrue(entry['state_label'])
        self._send(request.total_amount, self._sd(request))
        self.assertTrue(request.sd_slip_id)
        self.assertEqual(request.state, 'sd_received')

    def test_served_at_branch_gives_the_branch(self):
        """The branch chosen in 'Served at' is the request's Branch / Site, so the
        cashiers of that branch (not national) see and take its deposit."""
        Account = self.env['account.analytic.account']
        plan = self.env['account.analytic.plan'].search([], limit=1) or \
            self.env['account.analytic.plan'].create({'name': 'Location'})
        branch = Account.create({'name': 'MEP Branch', 'plan_id': plan.id})
        other = Account.create({'name': 'MEP Other', 'plan_id': plan.id})
        ref = self.env.ref

        def cashier(login, node):
            return self.env['res.users'].with_context(no_reset_password=True).create({
                'name': login, 'login': login, 'allowed_node_ids': [(6, 0, node.ids)],
                'groups_id': [(6, 0, [ref('base.group_user').id, ref('point_of_sale.group_pos_user').id,
                                      ref('bn_medical_equipment.medical_equipment_pos_action_group').id,
                                      ref('bn_medical_equipment.medical_equipment_pos_security_deposit_action_group').id])]})
        ours, theirs = cashier('mep_branch', branch), cashier('mep_other', other)
        # a user of one branch: the branch is filled in by default
        self.assertEqual(self.env['medical.equipment'].with_user(ours).new({}).service_node_id, branch)
        request = self._request('cfo_approval')
        request.service_node_id = branch
        self.assertEqual(request.node_id, branch)
        Equipment = self.env['medical.equipment']
        ids = [r['id'] for r in Equipment.with_user(ours).bn_pos_me_requests(self.session.id)['requests']]
        self.assertIn(request.id, ids)
        ids = [r['id'] for r in Equipment.with_user(theirs).bn_pos_me_requests(self.session.id)['requests']]
        self.assertNotIn(request.id, ids)

    def test_settled_equipment_moves_no_pos_stock(self):
        """The equipment of a settled request leaves stock by the request's
        Validate (with its serials), not a second time by the POS picking."""
        request = self._request('sd_received')
        order, _ui = self._send(0, self._settle(request))
        order.source_document = request.name
        line = self.env['pos.order.line'].create({
            'order_id': order.id, 'product_id': self.product.id, 'qty': 1, 'price_unit': 0,
            'price_subtotal': 0, 'price_subtotal_incl': 0})
        other = self.env['product.product'].create({'name': 'MEP Other', 'detailed_type': 'product'})
        sold = self.env['pos.order.line'].create({
            'order_id': order.id, 'product_id': other.id, 'qty': 1, 'price_unit': 0,
            'price_subtotal': 0, 'price_subtotal_incl': 0})
        self.assertEqual(order._bn_stock_elsewhere_lines(), line)
        picking_type = self.config.picking_type_id
        dest = self.env.ref('stock.stock_location_customers')
        pickings = self.env['stock.picking']._create_picking_from_pos_order_lines(dest.id, line, picking_type)
        self.assertFalse(pickings, 'the equipment line makes no POS picking')
        pickings = self.env['stock.picking']._create_picking_from_pos_order_lines(dest.id, line | sold, picking_type)
        self.assertEqual(pickings.move_ids.product_id, other)

    def test_settle_offline_with_stop_negative_stock(self):
        """Stop Negative Stock does not refuse the settle order of a request
        (offline, synced later): its equipment leaves stock by the request."""
        self.env.company.stop_negative_stock = True
        request = self._request('sd_received')
        chair = {'product_id': self.product.id, 'qty': 1, 'price_unit': 0, 'price_subtotal': 0,
                 'price_subtotal_incl': 0, 'discount': 0, 'tax_ids': [[6, 0, []]]}
        order, _ui = self._send(request.total_amount, self._settle(request), [chair], source=request.name)
        self.assertEqual(order.state, 'paid')
        self.assertIn(self.product, order.lines.product_id)
        # another storable product with no stock is still refused
        other = self.env['product.product'].create({'name': 'MEP No Stock', 'detailed_type': 'product'})
        with self.assertRaises(Exception), mute_logger('odoo.addons.point_of_sale.models.pos_order', 'odoo.http'):
            self._send(0, {}, [dict(chair, product_id=other.id)])

    # -- the order must carry the request's lines -----------------------------

    @mute_logger('odoo.addons.bn_pos_custom_action.models.pos_order')
    def test_set_aside_request_not_paid_by_the_next_person(self):
        """The reported case: the cashier loads a request's deposit, sets the
        person aside (deletes the line) and serves someone else on the same
        order. The request stays unpaid, so it can be received later."""
        request = self._request('cfo_approval')
        # the request's line deleted on the POS: only the next person's donation is sent
        other = self.env['product.product'].create({'name': 'MEP Other Donation', 'detailed_type': 'service'})
        order, _ui = self._send(request.total_amount, self._sd(request), product=other, program=False)
        self.assertEqual(request.state, 'cfo_approval')
        self.assertFalse(request.sd_slip_id)
        self.assertEqual(order.state, 'paid')
        self.assertIn(request.name, order.bn_program_issue)
        self.assertTrue(any('was not applied' in note for note in self._notes(request)))

    @mute_logger('odoo.addons.bn_pos_custom_action.models.pos_order')
    def test_security_deposit_exact_amount(self):
        for amount in (999, 1001, 0):
            with self.subTest(amount=amount):
                request = self._request('cfo_approval')
                order, _ui = self._send(amount, self._sd(request))
                self.assertEqual(order.state, 'paid')
                self.assertEqual(request.state, 'cfo_approval')
                self.assertFalse(request.sd_slip_id)
                self.assertTrue(order.bn_program_issue)

    @mute_logger('odoo.addons.bn_pos_custom_action.models.pos_order')
    def test_settle_exact_amount(self):
        """Equipment, deposit refund and donate: the request's amounts only."""
        received, refund, donate = self._request('sd_received'), self._request('refund'), self._request('donate')
        donate.remaining_amount = 300
        for request, amount in ((received, received.total_amount - 1), (refund, -refund.total_amount + 1),
                                (donate, -299)):
            self._send(amount, self._settle(request))
        self.assertEqual(received.state, 'sd_received')
        self.assertEqual(refund.state, 'refund')
        self.assertEqual(donate.remaining_amount, 300)

    def test_zero_percent_request_settled_for_zero(self):
        """A 0% deposit request skips the deposit; its equipment is settled for 0."""
        request = self._request('sd_received')
        request.medical_equipment_line_ids.write({'security_deposit': 0})
        self.assertEqual(request.total_amount, 0)
        order, _ui = self._send(0, self._settle(request))
        self.assertFalse(order.bn_program_issue)
        self.assertEqual(request.state, 'payment_received')

    def test_audit_finds_requests_settled_without_their_line(self):
        """Orders paid before the lines were checked: the audit lists the
        request settled by an order that does not carry its line."""
        good, wrong = self._request('cfo_approval'), self._request('cfo_approval')
        Order = self.env['pos.order']
        right_order, _ui = self._send(good.total_amount, self._sd(good), source=good.name)
        self.env.company.medical_equipment_security_depsoit_product = self.pay_product.name
        other = self.env['product.product'].create({'name': 'MEP Other Donation', 'detailed_type': 'service'})
        wrong_order = Order.create({
            'name': 'MEP Audit Order', 'session_id': self.session.id, 'amount_total': 1000, 'amount_tax': 0, 'amount_paid': 1000,
            'amount_return': 0, 'state': 'paid', 'source_document': wrong.name,
            'lines': [(0, 0, {'product_id': other.id, 'qty': 1, 'price_unit': 1000,
                              'price_subtotal': 1000, 'price_subtotal_incl': 1000})]})
        listed = Order._bn_program_audit()
        self.assertIn(wrong_order, listed)
        self.assertIn(wrong.name, wrong_order.bn_program_issue)
        self.assertNotIn(right_order, listed)
        # run again: noted once
        Order._bn_program_audit()
        self.assertEqual(wrong_order.bn_program_issue.count(wrong.name), 1)

    # -- cheque cancelled before deposit ------------------------------------

    def test_cancelled_cheque_cancels_the_pending_deposit(self):
        """The deposit waiting for its cheque is cancelled; a new one can be taken."""
        request = self._request('cfo_approval')
        order, _ui = self._send(request.total_amount, self._sd(request))
        deposit = request.sd_slip_id
        # as the cheque left it: pending, the request still waiting
        deposit.state = 'pending'
        request.state = 'cfo_approval'
        cheque = self.env['pos.cheque'].create({
            'name': 'MEP-CHQ-1', 'source_model': 'medical_equipment', 'source_record_id': request.id,
            'medical_security_deposit_id': deposit.id})
        order.pos_cheque_id = cheque
        order._bn_reverse_programs('Donor stopped the cheque')
        self.assertEqual(deposit.state, 'cancel')
        self.assertEqual(request.state, 'cfo_approval')
        self.assertTrue(any('Donor stopped the cheque' in note for note in self._notes(request)))
        # paid again by cash: the deposit is received
        self._send(request.total_amount, self._sd(request))
        self.assertEqual((deposit.state, request.state), ('paid', 'sd_received'))

    def test_cancelled_cheque_takes_the_settlement_back(self):
        request = self._request('sd_received')
        order, _ui = self._send(request.total_amount, self._settle(request), source=request.name)
        self.assertEqual(request.state, 'payment_received')
        order._bn_reverse_programs('Wrong cheque')
        self.assertEqual(request.state, 'sd_received')
        # found by its order as well (no source document)
        other = self._request('sd_received')
        order, _ui = self._send(other.total_amount, self._settle(other))
        order._bn_reverse_programs('Wrong cheque')
        self.assertEqual(other.state, 'sd_received')

    def test_cancelled_cheque_of_a_donation_refused(self):
        request = self._request('donate')
        request.remaining_amount = 300
        order, _ui = self._send(-300, self._settle(request), source=request.name)
        with self.assertRaisesRegex(UserError, 'by hand'):
            order._bn_reverse_programs('Wrong cheque')

    # -- refund from the backend; reject -------------------------------------

    def _refund(self, order):
        refund = self.env['pos.order'].browse(order.refund()['res_id'])
        refund.add_payment({'pos_order_id': refund.id, 'amount': refund.amount_total,
                            'payment_method_id': self.cash_method.id})
        refund.action_pos_order_paid()
        return refund

    def test_refund_cancels_the_cash_deposit(self):
        request = self._request('cfo_approval')
        order, _ui = self._send(request.total_amount, self._sd(request))
        deposit = request.sd_slip_id
        self.assertEqual((deposit.state, deposit.pos_order_id, request.state), ('paid', order, 'sd_received'))
        self._refund(order)
        self.assertEqual((deposit.state, request.state), ('cancel', 'cfo_approval'), 'waits for a new deposit')

    def test_refund_refused_once_the_deposit_is_used(self):
        request = self._request('cfo_approval')
        order, _ui = self._send(request.total_amount, self._sd(request))
        request.state = 'validate'  # the equipment handed over
        with self.assertRaisesRegex(UserError, 'already used'):
            order.refund()
        self.assertEqual(request.sd_slip_id.state, 'paid')

    def test_reject_refused_while_the_deposit_cheque_is_pending(self):
        request = self._request('cfo_approval')
        deposit = request._receive_security_deposit('pending', {'cheque_no': 'MEP-CHQ-9'})
        with self.assertRaisesRegex(UserError, 'MEP-CHQ-9|still pending'):
            request.action_reject()
        self.assertEqual(request.state, 'cfo_approval')
        deposit.state = 'cancel'
        request.action_reject()
        self.assertEqual(request.state, 'closed')

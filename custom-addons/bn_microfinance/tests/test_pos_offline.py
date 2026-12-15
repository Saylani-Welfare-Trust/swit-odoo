from datetime import timedelta

from odoo import fields
from odoo.tests import tagged
from odoo.tools import mute_logger

from . import test_microfinance


@tagged('post_install', '-at_install')
class TestMicrofinancePosOffline(test_microfinance.TestMicrofinance):
    """Security deposit, installment and recovery taken at the POS, also
    offline: the POS keeps the cashier's loans, and the server applies the
    payment to the loan when it receives the paid order (once)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        journal = env['account.journal'].create({'name': 'MFP Cash', 'code': 'MFPC', 'type': 'cash'})
        cls.cash_method = env['pos.payment.method'].create({'name': 'Cash Gulshan', 'journal_id': journal.id})
        cls.config = env['pos.config'].create({'name': 'MFP Counter', 'payment_method_ids': [(6, 0, cls.cash_method.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        Product = env['product.product']
        cls.sd_product = Product.create({'name': 'MFP Security Deposit', 'detailed_type': 'service',
                                         'available_in_pos': True, 'taxes_id': [(5,)]})
        cls.inst_product = Product.create({'name': 'MFP Installment', 'detailed_type': 'service',
                                           'available_in_pos': True, 'taxes_id': [(5,)]})
        env.company.write({'microfinance_security_depsoit_product': cls.sd_product.name,
                           'microfinance_intallement_product': cls.inst_product.name})
        cls.n = 0

    def _approved(self):
        loan = self.env['microfinance'].with_user(self.user).create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': self.scheme.id,
            'microfinance_scheme_line_id': self.cash_line.id, 'product_id': self.cash_product.id})
        loan.no_of_installment_id = self.cash_product_line.installment_ids
        loan.action_move_to_hod()
        loan.with_user(self.hod).action_move_to_member()
        loan.with_user(self.member).action_approve()
        loan.action_sd_slip()
        return loan

    def _done(self):
        loan = self._loan(self.cash_line, self.cash_product_line)
        loan.action_move_to_treasury()
        loan.sudo()._complete_application()
        self.assertEqual(loan.state, 'done')
        return loan

    def _ui(self, product, amount, mf_data, uid=None):
        """A paid order as the POS sends it, online or later from offline."""
        if uid is None:
            type(self).n += 1
            uid = '90001-001-%04d' % self.n
        date = fields.Datetime.to_string(fields.Datetime.now())
        line = {'product_id': product.id, 'qty': 1, 'price_unit': amount, 'price_subtotal': amount,
                'price_subtotal_incl': amount, 'discount': 0, 'tax_ids': [[6, 0, []]], 'bn_program': 'microfinance'}
        return {'id': uid, 'to_invoice': False, 'data': {
            'name': 'Order %s' % uid, 'uid': uid, 'sequence_number': 1,
            'amount_paid': amount, 'amount_total': amount, 'amount_tax': 0, 'amount_return': 0,
            'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
            'partner_id': self.donee.id, 'user_id': self.env.uid, 'creation_date': date, 'date_order': date,
            'fiscal_position_id': False, 'lines': [[0, 0, line]],
            'extra_data': {'microfinance': mf_data},
            'statement_ids': [[0, 0, {'name': date, 'payment_method_id': self.cash_method.id, 'amount': amount}]]}}

    def _send(self, product, amount, mf_data):
        ui = self._ui(product, amount, mf_data)
        Order = self.env['pos.order']
        return Order.browse(Order.create_from_ui([ui])[0]['id']), ui

    def _slips(self, loan, payment_type):
        return self.env['microfinance.installment'].search([
            ('microfinance_id', '=', loan.id), ('payment_type', '=', payment_type)])

    # -- what the POS keeps -------------------------------------------------

    def test_loans_kept_on_the_pos(self):
        approved, done = self._approved(), self._done()
        # no Microfinance POS right: an empty answer, no access error logged on each POS load
        self.assertEqual(self.env['microfinance'].with_user(self.user).bn_pos_mf_loans(self.session.id),
                         {'no_access': True, 'loans': [], 'partners': []})
        data = self.env['microfinance'].with_user(self.cashier).bn_pos_mf_loans(self.session.id)
        loans = {loan['id']: loan for loan in data['loans']}
        self.assertIn(approved.id, loans)
        self.assertIn(done.id, loans)
        self.assertNotEqual((loans[approved.id]['deposit'] or {}).get('state'), 'paid')
        self.assertFalse(loans[approved.id]['lines'])
        self.assertEqual(len(loans[done.id]['lines']), len(done.microfinance_line_ids))
        self.assertEqual(loans[done.id]['deposit']['state'], 'paid')
        self.assertIn(self.donee.id, [p['id'] for p in data['partners']])
        one = self.env['microfinance'].with_user(self.cashier).bn_pos_mf_loan(' %s ' % done.name, self.session.id)
        self.assertEqual([loan['id'] for loan in one['loans']], [done.id])

    def test_duplicated_loan_gets_its_own_number(self):
        loan = self._done()
        copy = loan.sudo().copy()
        self.assertTrue(copy.name.startswith('MF/'))
        self.assertNotEqual(copy.name, loan.name, 'the POS finds a loan by its number')

    # -- security deposit ---------------------------------------------------

    def test_security_deposit_applied_once(self):
        loan = self._approved()
        mf = {'microfinance_id': loan.id, 'record_number': loan.name, 'security_desposit': True,
              'amount': loan.security_deposit}
        order, ui = self._send(self.sd_product, loan.security_deposit, mf)
        self.assertEqual(order.state, 'paid')
        slip = self._slips(loan, 'security')
        self.assertEqual(len(slip), 1)
        self.assertEqual((slip.state, slip.amount, slip.payment_method), ('paid', loan.security_deposit, 'cash'),
                         '"Cash Gulshan" is cash, not cheque')
        self.assertEqual(loan.sd_slip_id, slip)
        self.assertEqual(slip.pos_reference, order.pos_reference)
        # the same order sent again (sync retried) is skipped, and applying it again does nothing
        self.assertEqual(self.env['pos.order'].create_from_ui([ui]), [])
        order.sudo()._bn_mf_apply(mf)
        self.assertEqual(len(self._slips(loan, 'security')), 1)
        # Proceed now finds the deposit
        loan.sudo().delivery_date = fields.Date.today()
        loan.action_move_to_treasury()
        self.assertEqual(loan.state, 'treasury')

    def test_security_deposit_paid_twice_offline(self):
        loan = self._approved()
        mf = {'microfinance_id': loan.id, 'record_number': loan.name, 'security_desposit': True}
        self._send(self.sd_product, loan.security_deposit, mf)
        first = loan.sd_slip_id
        self._send(self.sd_product, loan.security_deposit, mf)
        slips = self._slips(loan, 'security')
        self.assertEqual(len(slips), 2, 'the second payment is kept on its own slip')
        self.assertEqual(loan.sd_slip_id, first)
        self.assertIn('already', loan.message_ids[0].body)

    # -- installments -------------------------------------------------------

    def test_installment_paid_oldest_first(self):
        loan = self._done()
        lines = loan.microfinance_line_ids.sorted(lambda l: (l.due_date, l.id))
        first_amount = lines[0].amount
        paid = first_amount + 1000
        mf = {'microfinance_id': loan.id, 'record_number': loan.name,
              'microfinance_line_ids': [{'id': lines[0].id}]}
        before = sum(loan.microfinance_line_ids.mapped('remaining_amount'))
        order, ui = self._send(self.inst_product, paid, mf)
        self.assertEqual(lines[0].state, 'paid')
        self.assertEqual((lines[1].state, lines[1].paid_amount), ('partial', 1000))
        self.assertEqual(sum(loan.microfinance_line_ids.mapped('remaining_amount')), before - paid)
        self.assertTrue(order.has_microfinance_remaining)
        self.assertEqual(order.microfinance_remaining_amount, before - paid)
        self.assertEqual(len(self._slips(loan, 'installment')), 1)
        order.sudo()._bn_mf_apply(mf)
        self.assertEqual(len(self._slips(loan, 'installment')), 1, 'applied twice: counted once')
        self.assertEqual(sum(loan.microfinance_line_ids.mapped('remaining_amount')), before - paid)
        # the POS's copy no longer lists the paid line
        data = self.env['microfinance'].with_user(self.cashier).bn_pos_mf_loan(loan.name)
        self.assertNotIn(lines[0].id, [l['id'] for l in data['loans'][0]['lines']])

    def test_installment_more_than_due(self):
        loan = self._done()
        total = sum(loan.microfinance_line_ids.mapped('remaining_amount'))
        mf = {'microfinance_id': loan.id, 'record_number': loan.name,
              'microfinance_line_ids': [{'id': loan.microfinance_line_ids[0].id}]}
        self._send(self.inst_product, total + 500, mf)
        self.assertEqual(set(loan.microfinance_line_ids.mapped('state')), {'paid'})
        self.assertIn('more than the installments', loan.message_ids[0].body)

    # -- recovery -----------------------------------------------------------

    def _recovery(self):
        loan = self._done()
        loan.microfinance_line_ids[-1].sudo().due_date = fields.Date.today().replace(year=fields.Date.today().year - 1)
        loan.action_send_to_recovery()
        return loan, loan.microfinance_recovery_line_ids.sorted(lambda l: (l.due_date, l.id))

    def _recovery_data(self, loan, lines):
        return {'microfinance_id': loan.id, 'record_number': loan.name,
                'microfinance_recovery_line_ids': [{'id': l.id} for l in lines]}

    def test_recovery_paid(self):
        loan, lines = self._recovery()
        rec = lines[:2]
        mf = self._recovery_data(loan, rec)
        order, ui = self._send(self.inst_product, sum(rec.mapped('amount')), mf)
        self.assertEqual(set(rec.mapped('state')), {'paid'})
        self.assertEqual(rec.mapped('paid_amount'), rec.mapped('amount'))
        data = self.env['microfinance'].with_user(self.cashier).bn_pos_mf_loan(loan.name)
        self.assertFalse(set(rec.ids) & {l['id'] for l in data['loans'][0]['recovery_lines']})
        # paid again from another offline order: the money goes to the next lines due
        rest = lines - rec
        self._send(self.inst_product, sum(rec.mapped('amount')), mf)
        self.assertTrue(rest[:1].paid_amount, 'the second payment settles the next line due')
        self.assertFalse(lines.filtered(lambda l: l.paid_amount > l.amount), 'no line is paid twice')

    def test_recovery_paid_in_part_oldest_first(self):
        """A recovery installment can be paid in part: the oldest line due
        first, the rest stays due (Partial), the POS gets what is left."""
        loan, lines = self._recovery()
        part = lines[0].amount / 2
        self._send(self.inst_product, part, self._recovery_data(loan, lines[1:2]))
        self.assertEqual((lines[0].state, lines[0].paid_amount), ('partial', part), 'oldest first')
        self.assertFalse(lines[1].paid_amount)
        data = self.env['microfinance'].with_user(self.cashier).bn_pos_mf_loan(loan.name)
        kept = {l['id']: l for l in data['loans'][0]['recovery_lines']}
        self.assertEqual(kept[lines[0].id]['remaining_amount'], lines[0].amount - part)
        # the rest of it, and the next one
        self._send(self.inst_product, lines[0].amount - part + lines[1].amount, self._recovery_data(loan, lines[:2]))
        self.assertEqual(lines[:2].mapped('state'), ['paid', 'paid'])

    def test_recovery_more_than_due(self):
        loan, lines = self._recovery()
        total = sum(lines.mapped('amount'))
        self._send(self.inst_product, total + 300, self._recovery_data(loan, lines))
        self.assertEqual(set(lines.mapped('state')), {'paid'})
        self.assertIn('more than the recovery installments', loan.message_ids[0].body)

    # -- the order must carry the loan's lines --------------------------------

    @mute_logger('odoo.addons.bn_pos_custom_action.models.pos_order')
    def test_security_deposit_exact_amount(self):
        """Short, over or 0: the deposit is not received (the order stays, with a note)."""
        for amount in ('short', 'over', 'zero'):
            with self.subTest(amount=amount):
                loan = self._approved()
                paid = {'short': loan.security_deposit - 1, 'over': loan.security_deposit + 1, 'zero': 0}[amount]
                mf = {'microfinance_id': loan.id, 'record_number': loan.name, 'security_desposit': True}
                order, _ui = self._send(self.sd_product, paid, mf)
                self.assertEqual(order.state, 'paid')
                self.assertNotIn('paid', self._slips(loan, 'security').mapped('state'), 'the slip stays unpaid')
                self.assertTrue(order.bn_program_issue)
                self.assertIn('was not applied', loan.message_ids[0].body)

    @mute_logger('odoo.addons.bn_pos_custom_action.models.pos_order')
    def test_set_aside_loan_not_paid_by_the_next_person(self):
        """The cashier removed the loan's lines and took another donation on
        the same order: the loan is not paid by it."""
        loan = self._approved()
        mf = {'microfinance_id': loan.id, 'record_number': loan.name, 'security_desposit': True}
        ui = self._ui(self.sd_product, loan.security_deposit, mf)
        ui['data']['lines'][0][2]['bn_program'] = False
        ui['data']['lines'][0][2]['product_id'] = self.cash_product.id
        Order = self.env['pos.order']
        order = Order.browse(Order.create_from_ui([ui])[0]['id'])
        self.assertNotIn('paid', self._slips(loan, 'security').mapped('state'), 'the slip stays unpaid')
        self.assertIn(loan.name, order.bn_program_issue)

    def test_overdue_recovery_lines_paid(self):
        """Recovery lines overdue from earlier months are paid with this month's."""
        loan, lines = self._recovery()
        lines[0].sudo().due_date = fields.Date.today() - timedelta(days=90)
        lines[1].sudo().due_date = fields.Date.today()
        rec = lines[:2]
        data = self.env['microfinance'].with_user(self.cashier).bn_pos_mf_loan(loan.name)
        kept = {l['id']: l['due_date'] for l in data['loans'][0]['recovery_lines']}
        self.assertEqual(kept[lines[0].id], fields.Date.to_string(lines[0].due_date), 'the POS gets the overdue line')
        mf = {'microfinance_id': loan.id, 'record_number': loan.name,
              'microfinance_recovery_line_ids': [{'id': l.id} for l in rec]}
        self._send(self.inst_product, sum(rec.mapped('amount')), mf)
        self.assertEqual(set(rec.mapped('state')), {'paid'})
        self.assertFalse(lines[2:].filtered(lambda l: l.paid_amount), 'later lines stay unpaid')

    # -- a failure does not lose the order -----------------------------------

    @mute_logger('odoo.addons.bn_microfinance.models.pos_order')
    def test_unknown_loan_keeps_the_order(self):
        order, _ui = self._send(self.sd_product, 100, {'microfinance_id': 0, 'record_number': 'NOPE/1',
                                                        'security_desposit': True})
        self.assertEqual(order.state, 'paid')

    # -- cheque cancelled before deposit -----------------------------------

    def _cancel_cheque(self, order, number):
        """The order was paid by a cheque still in the till: Treasury cancels it."""
        cheque = self.env['pos.cheque'].create({'name': number, 'pos_order_id': order.id})
        order.pos_cheque_id = cheque
        refund = cheque.action_cancel_pending('Cheque returned by the donee')
        self.assertEqual((cheque.state, refund.amount_total), ('cancel', -order.amount_total))
        return cheque

    def test_cancelled_cheque_takes_the_installments_back(self):
        loan = self._done()
        lines = loan.microfinance_line_ids.sorted(lambda l: (l.due_date, l.id))
        before = sum(loan.microfinance_line_ids.mapped('remaining_amount'))
        # paid in cash first, then by cheque: the cheque's part is taken off, the cash part stays
        cash_order, _ui = self._send(self.inst_product, lines[0].amount, {
            'microfinance_id': loan.id, 'record_number': loan.name, 'microfinance_line_ids': [{'id': lines[0].id}]})
        cheque_order, _ui = self._send(self.inst_product, lines[1].amount + 500, {
            'microfinance_id': loan.id, 'record_number': loan.name, 'microfinance_line_ids': [{'id': lines[1].id}]})
        self.assertEqual((lines[1].state, lines[2].paid_amount), ('paid', 500))
        self._cancel_cheque(cheque_order, 'MFC-1')
        self.assertEqual(lines[0].state, 'paid', 'the cash payment stays')
        self.assertEqual((lines[1].state, lines[1].paid_amount, lines[2].state, lines[2].paid_amount),
                         ('unpaid', 0, 'unpaid', 0))
        self.assertEqual(sum(loan.microfinance_line_ids.mapped('remaining_amount')), before - lines[0].amount)
        slips = self._slips(loan, 'installment')
        self.assertEqual(sorted(slips.mapped('state')), ['cancel', 'paid'])
        self.assertIn('MFC-1', loan.message_ids[0].body)
        self.assertTrue(cash_order.state in ('paid', 'done'))

    def test_cancelled_cheque_cancels_the_security_deposit(self):
        loan = self._approved()
        order, _ui = self._send(self.sd_product, loan.security_deposit, {
            'microfinance_id': loan.id, 'record_number': loan.name, 'security_desposit': True,
            'amount': loan.security_deposit})
        self.assertEqual(loan.sd_slip_id.state, 'paid')
        self._cancel_cheque(order, 'MFC-2')
        self.assertEqual(loan.sd_slip_id.state, 'cancel', 'the loan waits for a new deposit')

    def test_cancelled_cheque_takes_the_recovery_back(self):
        loan, lines = self._recovery()
        due = lines[0].amount
        order, _ui = self._send(self.inst_product, due, self._recovery_data(loan, lines[:1]))
        order.source_document = loan.name
        self.assertEqual(lines[0].state, 'paid')
        self._cancel_cheque(order, 'MFC-3')
        self.assertEqual((lines[0].state, lines[0].paid_amount), ('unpaid', 0))


    # -- refund from the backend --------------------------------------------

    def _refund(self, order):
        refund = self.env['pos.order'].browse(order.refund()['res_id'])
        refund.action_cfo_approval()
        refund.add_payment({'pos_order_id': refund.id, 'amount': refund.amount_total,
                            'payment_method_id': self.cash_method.id})
        refund.action_pos_order_paid()
        return refund

    def test_refund_takes_the_installment_back(self):
        loan = self._done()
        line = loan.microfinance_line_ids.sorted(lambda l: (l.due_date, l.id))[0]
        order, _ui = self._send(self.inst_product, line.amount, {
            'microfinance_id': loan.id, 'record_number': loan.name, 'microfinance_line_ids': [{'id': line.id}]})
        self.assertEqual(line.state, 'paid')
        refund = self._refund(order)
        self.assertEqual((line.state, line.paid_amount), ('unpaid', 0))
        self.assertEqual(self._slips(loan, 'installment').state, 'cancel')
        self.assertIn(refund.name, loan.message_ids[0].body)

    def test_refund_cancels_the_security_deposit(self):
        loan = self._approved()
        order, _ui = self._send(self.sd_product, loan.security_deposit, {
            'microfinance_id': loan.id, 'record_number': loan.name, 'security_desposit': True,
            'amount': loan.security_deposit})
        self._refund(order)
        self.assertEqual(loan.sd_slip_id.state, 'cancel')

# the loan set-up of TestMicrofinance, not its tests (they run there)
for _name in dir(test_microfinance.TestMicrofinance):
    if _name.startswith('test_') and _name not in TestMicrofinancePosOffline.__dict__:
        setattr(TestMicrofinancePosOffline, _name, None)

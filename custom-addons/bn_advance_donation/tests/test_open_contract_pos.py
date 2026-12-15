# -*- coding: utf-8 -*-
from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestOpenContractPos(TransactionCase):
    """A POS order paid with the Advance Donation payment method makes the
    open contract's lines from its order lines, disbursed at once."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        ref = env.ref
        cls.ad_account = env['account.account'].create({
            'name': 'Advance Donation Liability OC', 'code': 'ADL0C1', 'account_type': 'liability_current'})
        cash_journal = env['account.journal'].create({'name': 'OCP Cash', 'code': 'OCPC', 'type': 'cash'})
        cls.cash = env['pos.payment.method'].create({'name': 'OCP Cash', 'journal_id': cash_journal.id})
        cls.cheque_method = env['pos.payment.method'].create({
            'name': 'OCP Cheque', 'journal_id': env['account.journal'].create(
                {'name': 'OCP Cheque Bank', 'code': 'OCPQ', 'type': 'bank'}).id})
        cls.ad_method = env['pos.payment.method'].create({
            'name': 'Advance Donation', 'is_advance_donation': True, 'receivable_account_id': cls.ad_account.id})
        cls.config = env['pos.config'].create({
            'name': 'OCP Counter', 'payment_method_ids': [(6, 0, (cls.cash | cls.cheque_method | cls.ad_method).ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.rice = env['product.product'].create({
            'name': 'OCP Rice', 'detailed_type': 'consu', 'available_in_pos': True, 'taxes_id': [(5,)]})
        cls.oil = env['product.product'].create({
            'name': 'OCP Oil', 'detailed_type': 'consu', 'available_in_pos': True, 'taxes_id': [(5,)]})
        cls.donor_ac = env['product.product'].create({
            'name': 'OCP Donor A/c', 'detailed_type': 'service', 'available_in_pos': True, 'taxes_id': [(5,)],
            'property_account_income_id': cls.ad_account.id})
        cls.donor_ac.product_tmpl_id.is_advance_donation = True
        cls.donor = env['res.partner'].create({'name': 'OCP Donor'})
        cls.other = env['res.partner'].create({'name': 'OCP Other'})
        cls.category = env['advance.donation.category'].create({'name': 'OCP Cat'})
        env.company.advance_donation_journal_id = env['account.journal'].create(
            {'name': 'OCP Bank', 'code': 'OCPB', 'type': 'bank', 'company_id': env.company.id})
        Users = env['res.users']
        cls.cashier = Users.create({'name': 'OCP Cashier', 'login': 'ocp_cashier', 'all_nodes': True, 'groups_id': [
            (6, 0, [ref('base.group_user').id, ref('point_of_sale.group_pos_user').id,
                    ref('bn_advance_donation.advance_donation_pos_action_group').id])]})
        cls.plain_cashier = Users.create({'name': 'OCP Plain', 'login': 'ocp_plain', 'all_nodes': True, 'groups_id': [
            (6, 0, [ref('base.group_user').id, ref('point_of_sale.group_pos_user').id])]})
        cls.manager = Users.create({'name': 'OCP Manager', 'login': 'ocp_manager', 'all_nodes': True, 'groups_id': [
            (6, 0, [ref('base.group_user').id, ref('bn_advance_donation.group_adv_don_menu').id,
                    ref('bn_advance_donation.group_adv_don_manager').id])]})
        cls.n = 0

    def _contract(self, funded=1000, **vals):
        contract = self.env['advance.donation'].create(dict({
            'donor_id': self.donor.id, 'category_id': self.category.id,
            'contract_type': 'open_contract', 'total_product_amount': 2000}, **vals))
        contract.action_send_for_approval()
        contract.sudo().write({'state': 'approved', 'approved_date': fields.Datetime.now()})
        if funded:
            receipt = self.env['advance.donation.receipt'].create(
                {'donor_id': contract.donor_id.id, 'amount': funded, 'payment_type': 'cash'})
            receipt.action_paid()
            contract.allocate_payment(funded, receipt.ids)
        return contract

    def _send(self, lines, payments, contract=None, partner=None, deposit=None):
        type(self).n += 1
        uid = '90021-001-%04d' % self.n
        date = fields.Datetime.to_string(fields.Datetime.now())
        total = sum(qty * price for _p, qty, price in lines)
        ui_lines = [[0, 0, {'product_id': product.id, 'qty': qty, 'price_unit': price,
                            'price_subtotal': qty * price, 'price_subtotal_incl': qty * price,
                            'discount': 0, 'tax_ids': [[6, 0, []]]}] for product, qty, price in lines]
        extra = {'advance_donation_oc': {'id': contract.id, 'name': contract.name}} if contract else False
        if deposit:
            extra = {'advance_donation_oc_deposit': {'id': deposit.id, 'name': deposit.name}}
        ui = {'id': uid, 'to_invoice': False, 'data': {
            'name': 'Order %s' % uid, 'uid': uid, 'sequence_number': 1,
            'amount_paid': total, 'amount_total': total, 'amount_tax': 0, 'amount_return': 0,
            'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
            'partner_id': (partner or self.donor).id, 'user_id': self.env.uid, 'creation_date': date,
            'date_order': date, 'fiscal_position_id': False, 'lines': ui_lines, 'extra_data': extra,
            'statement_ids': [[0, 0, {'name': date, 'payment_method_id': method.id, 'amount': amount}]
                              for method, amount in payments]}}
        Order = self.env['pos.order']
        return Order.browse(Order.create_from_ui([ui])[0]['id'])

    def test_payment_method_setup(self):
        with self.assertRaises(ValidationError, msg='needs the liability account'):
            self.env['pos.payment.method'].create({'name': 'AD bad', 'is_advance_donation': True})
        with self.assertRaises(ValidationError, msg='no journal'):
            self.env['pos.payment.method'].create({
                'name': 'AD bad 2', 'is_advance_donation': True, 'receivable_account_id': self.ad_account.id,
                'journal_id': self.cash.journal_id.id})
        self.assertIn('is_advance_donation',
                      self.session._loader_params_pos_payment_method()['search_params']['fields'])

    def test_pos_lists_and_checks_contracts(self):
        contract = self._contract(funded=500, credit_limit_active=True, credit_limit=200)
        self._contract(funded=0)  # nothing to use: not listed
        closed = self._contract(funded=300)
        closed.sudo().is_closed = True
        Contract = self.env['advance.donation'].with_user(self.cashier)
        listed = Contract.get_pos_open_contracts(self.donor.id)
        self.assertEqual([c['id'] for c in listed], [contract.id])
        self.assertEqual((listed[0]['balance'], listed[0]['available']), (500, 700))
        self.assertEqual(Contract.check_pos_amount(contract.id, self.donor.id, 400)['status'], 'ok')
        self.assertEqual(Contract.check_pos_amount(contract.id, self.donor.id, 650)['status'], 'warn')
        self.assertEqual(Contract.check_pos_amount(contract.id, self.donor.id, 701)['status'], 'block')
        self.assertEqual(Contract.check_pos_amount(contract.id, self.other.id, 10)['status'], 'block',
                         'another donor')
        self.assertEqual(Contract.check_pos_amount(closed.id, self.donor.id, 10)['status'], 'block')
        with self.assertRaises(AccessError):
            self.env['advance.donation'].with_user(self.plain_cashier).get_pos_open_contracts(self.donor.id)

    def test_order_makes_disbursed_lines(self):
        contract = self._contract(funded=1000)
        order = self._send([(self.rice, 2, 300), (self.oil, 1, 250)], [(self.ad_method, 850)], contract)
        self.assertEqual(order.advance_donation_id, contract)
        self.assertFalse(order.bn_program_issue)
        lines = contract.advance_donation_lines.sorted('id')
        self.assertEqual(lines.mapped('product_id'), self.rice | self.oil)
        self.assertEqual(lines.mapped('amount'), [600, 250])
        self.assertEqual(lines.mapped('quantity'), [2, 1])
        self.assertTrue(all(lines.mapped('is_disbursed')))
        self.assertEqual(lines.mapped('state'), ['paid', 'paid'])
        self.assertEqual(lines.pos_order_id, order)
        self.assertEqual(lines.mapped('pos_order_line_id'), order.lines.sorted('id'))
        self.assertEqual(sum(contract.disbursement_line_ids.mapped('disbursed_amount')), 850)
        self.assertEqual(set(contract.disbursement_line_ids.mapped('disbursed_record')), {order.pos_reference})
        self.assertEqual((contract.oc_balance, contract.oc_used_amount), (150, 850))
        self.assertEqual(contract.pos_order_count, 1)
        # no cash receipt for an order paid from a contract
        self.assertFalse(self.env['advance.donation.receipt'].search([('pos_order_id', '=', order.id)]))

        # sent twice (offline retry): settled once
        order._bn_oc_apply({'id': contract.id})
        self.assertEqual(len(contract.advance_donation_lines), 2)

    def test_part_of_order_from_contract_rest_cash(self):
        contract = self._contract(funded=400)
        order = self._send([(self.rice, 1, 300), (self.oil, 1, 300)],
                           [(self.ad_method, 400), (self.cash, 200)], contract)
        lines = contract.advance_donation_lines.sorted('id')
        self.assertEqual(lines.mapped('amount'), [300, 100], 'the contract pays the first 400')
        self.assertEqual(contract.oc_balance, 0)
        self.assertFalse(order.bn_program_issue)

    def test_credit_order(self):
        contract = self._contract(funded=300, credit_limit_active=True, credit_limit=500)
        self._send([(self.rice, 1, 700)], [(self.ad_method, 700)], contract)
        line = contract.advance_donation_lines
        self.assertEqual((line.paid_amount, line.remaining_amount, line.state), (300, 400, 'partial'))
        self.assertEqual((contract.oc_credit_used, contract.oc_available), (400, 100))

    def test_contracts_kept_for_offline(self):
        """The POS keeps every usable open contract with its donor, to work offline."""
        mine = self._contract(funded=500, credit_limit_active=True, credit_limit=200)
        others = self._contract(funded=300, donor_id=self.other.id)
        empty = self._contract(funded=0)  # nothing to use yet: kept, a deposit can be taken offline
        closed = self._contract(funded=300)
        closed.sudo().is_closed = True
        Contract = self.env['advance.donation'].with_user(self.cashier)
        data = Contract.bn_pos_oc_contracts(self.session.id)
        kept = {c['id']: c for c in data['contracts']}
        self.assertIn(mine.id, kept)
        self.assertIn(others.id, kept)
        self.assertIn(empty.id, kept)
        self.assertEqual(kept[empty.id]['available'], 0)
        self.assertNotIn(closed.id, kept)
        # what the POS needs to check an amount offline, as the server does
        self.assertEqual(
            (kept[mine.id]['balance'], kept[mine.id]['available'], kept[mine.id]['credit_active'],
             kept[mine.id]['credit_limit'], kept[mine.id]['credit_used']), (500, 700, True, 200, 0))
        partners = {p['id']: p for p in data['partners']}
        self.assertIn(self.donor.id, partners)
        self.assertIn(self.other.id, partners)
        self.assertIn('name', partners[self.donor.id])
        # a cashier without the right: nothing kept, no access error on each POS load
        self.assertEqual(self.env['advance.donation'].with_user(self.plain_cashier).bn_pos_oc_contracts(
            self.session.id), {'no_access': True, 'contracts': [], 'partners': []})

    def test_offline_orders_settled_when_sent(self):
        """Two orders paid offline from the same contract, sent later: both
        settled; the one beyond what was left is noted, nothing is lost."""
        contract = self._contract(funded=500)
        first = self._send([(self.rice, 1, 300)], [(self.ad_method, 300)], contract)
        self.assertFalse(first.bn_program_issue)
        second = self._send([(self.oil, 1, 300)], [(self.ad_method, 300)], contract)
        self.assertEqual(sum(contract.advance_donation_lines.mapped('amount')), 600)
        self.assertEqual(contract.oc_credit_used, 100, 'what went beyond the balance is owed on credit')
        self.assertIn('beyond', second.bn_program_issue)
        # the same order sent twice is settled once
        second._bn_oc_apply({'id': contract.id})
        self.assertEqual(sum(contract.advance_donation_lines.mapped('amount')), 600)

    def test_problems_are_noted_not_lost(self):
        contract = self._contract(funded=500)
        # paid from the contract but for another customer: kept, not settled, noted
        order = self._send([(self.rice, 1, 200)], [(self.ad_method, 200)], contract, partner=self.other)
        self.assertEqual(order.state, 'paid')
        self.assertFalse(contract.advance_donation_lines)
        self.assertIn('belongs to', order.bn_program_issue)
        # paid with the method without a contract
        order = self._send([(self.rice, 1, 200)], [(self.ad_method, 200)])
        self.assertIn('without an open contract', order.bn_program_issue)
        # beyond what the contract allows (used meanwhile on another counter): settled, noted
        order = self._send([(self.rice, 1, 800)], [(self.ad_method, 800)], contract)
        self.assertEqual(contract.advance_donation_lines.amount, 800)
        self.assertIn('beyond', order.bn_program_issue)
        # a cash order is untouched
        order = self._send([(self.rice, 1, 100)], [(self.cash, 100)])
        self.assertFalse(order.advance_donation_id)
        self.assertFalse(order.bn_program_issue)

    # ------------------------------------------------------------------
    # Deposit at the POS: the donor gives the money for an open contract
    # ------------------------------------------------------------------
    def _receipts(self, order):
        return self.env['advance.donation.receipt'].search([('pos_order_id', '=', order.id)])

    def test_deposit_contracts_listed_even_empty(self):
        empty = self._contract(funded=0)
        Contract = self.env['advance.donation'].with_user(self.cashier)
        self.assertNotIn(empty.id, [c['id'] for c in Contract.get_pos_open_contracts(self.donor.id)],
                         'nothing to pay with')
        self.assertIn(empty.id, [c['id'] for c in Contract.get_pos_open_contracts(self.donor.id, deposit=True)],
                      'but it takes a deposit')

    def test_cash_deposit_funds_the_contract(self):
        contract = self._contract(funded=0)
        order = self._send([(self.donor_ac, 1, 500)], [(self.cash, 500)], deposit=contract)
        self.assertEqual(order.advance_donation_deposit_id, contract)
        self.assertFalse(order.bn_program_issue)
        receipt = self._receipts(order)
        self.assertEqual((receipt.amount, receipt.state), (500, 'paid'))
        self.assertIn(receipt, contract.donation_slip_ids)
        self.assertEqual((contract.oc_funded_amount, contract.oc_balance), (500, 500))
        self.assertEqual(contract.total_product_amount, 2000, 'within the contract amount')
        # the money is used at the next order
        used = self._send([(self.rice, 1, 200)], [(self.ad_method, 200)], contract)
        self.assertFalse(used.bn_program_issue)
        self.assertEqual(contract.oc_balance, 300)
        # sent again (offline retry): added once
        order._bn_oc_deposit_apply()
        self.assertEqual(contract.oc_funded_amount, 500)

    def test_deposit_beyond_contract_amount_raises_it(self):
        contract = self._contract(funded=1500)
        self._send([(self.donor_ac, 1, 1000)], [(self.cash, 1000)], deposit=contract)
        self.assertEqual(contract.total_product_amount, 2500)
        self.assertEqual(contract.oc_balance, 2500)
        self.assertTrue(contract.message_ids.filtered(lambda m: 'raised' in (m.body or '')))

    def test_deposit_pays_the_credit_first(self):
        contract = self._contract(funded=0, credit_limit_active=True, credit_limit=500)
        self._send([(self.rice, 1, 300)], [(self.ad_method, 300)], contract)
        self.assertEqual(contract.oc_credit_used, 300)
        self._send([(self.donor_ac, 1, 1000)], [(self.cash, 1000)], deposit=contract)
        self.assertEqual((contract.oc_credit_used, contract.oc_balance), (0, 700))

    def test_deposit_problems_are_noted_money_kept(self):
        contract = self._contract(funded=0)
        # for another donor's contract: the receipt stays free for Add Payment by hand
        order = self._send([(self.donor_ac, 1, 400)], [(self.cash, 400)], partner=self.other, deposit=contract)
        self.assertEqual(order.state, 'paid')
        self.assertFalse(order.advance_donation_deposit_id)
        self.assertIn('belongs to', order.bn_program_issue)
        self.assertEqual(self._receipts(order).state, 'paid')
        self.assertFalse(contract.donation_slip_ids)
        # no Advance Donation product: nothing to deposit
        order = self._send([(self.rice, 1, 100)], [(self.cash, 100)], deposit=contract)
        self.assertIn('no Advance Donation product', order.bn_program_issue)
        # the contract was closed meanwhile: noted, receipt kept free
        contract.sudo().is_closed = True
        order = self._send([(self.donor_ac, 1, 300)], [(self.cash, 300)], deposit=contract)
        self.assertIn('Deposit not added', order.bn_program_issue)
        self.assertFalse(contract.donation_slip_ids)

    def test_cheque_deposit_added_when_cleared(self):
        """A cheque deposit makes its receipt when the cheque is cleared: only then is it added."""
        contract = self._contract(funded=0)
        order = self._send([(self.donor_ac, 1, 600)], [(self.cheque_method, 600)], deposit=contract)
        self.assertEqual(order.advance_donation_deposit_id, contract)
        self.assertFalse(self._receipts(order), 'no cash receipt for a cheque')
        self.assertEqual(contract.oc_balance, 0)
        # what pos.cheque.action_clear does: the cheque receipt, then the deposit
        receipt = self.env['advance.donation.receipt'].create({
            'donor_id': self.donor.id, 'amount': 600, 'product_id': self.donor_ac.id, 'payment_type': 'cheque',
            'cheque_number': 'CHQ-1', 'pos_order_id': order.id, 'state': 'paid'})
        order._bn_oc_deposit_apply()
        self.assertIn(receipt, contract.donation_slip_ids)
        self.assertEqual(contract.oc_balance, 600)

    def test_deposit_taken_back_while_unused(self):
        contract = self._contract(funded=0)
        order = self._send([(self.donor_ac, 1, 500)], [(self.cash, 500)], deposit=contract)
        self._pay(self._refund(order), [(self.cash, -500)])
        self.assertEqual((contract.oc_funded_amount, contract.oc_balance), (0, 0))
        self.assertEqual(self._receipts(order).state, 'cancel')

    def test_deposit_used_cannot_be_taken_back(self):
        contract = self._contract(funded=0)
        order = self._send([(self.donor_ac, 1, 500)], [(self.cash, 500)], deposit=contract)
        self._send([(self.rice, 1, 300)], [(self.ad_method, 300)], contract)
        with self.assertRaisesRegex(UserError, 'already used'):
            self._refund(order)  # refused before anything is given back
        self.assertEqual(contract.oc_funded_amount, 500)

    # ------------------------------------------------------------------
    # OC7: refund gives the amount back to the contract
    # ------------------------------------------------------------------
    def _refund(self, order):
        if 'cfo_approval' not in dict(self.env['pos.order']._fields['state'].selection):
            self.skipTest('the CFO refund approval (bn_pos_order) is not installed')
        return self.env['pos.order'].browse(order.refund()['res_id'])

    def _pay(self, refund, payments):
        for method, amount in payments:
            refund.add_payment({'pos_order_id': refund.id, 'amount': amount, 'payment_method_id': method.id,
                                'name': 'refund'})
        refund.action_pos_order_paid()

    def test_refund_returns_to_contract(self):
        contract = self._contract(funded=1000)
        order = self._send([(self.rice, 2, 300), (self.oil, 1, 250)], [(self.ad_method, 850)], contract)
        self.assertEqual(set(order.lines.mapped('bn_program')), {'advance_donation_oc'})
        refund = self._refund(order)
        with self.assertRaises(UserError, msg='the contract part is not given back in cash'), \
                self.env.cr.savepoint():
            self._pay(refund, [(self.cash, -850)])
        self._pay(refund, [(self.ad_method, -850)])
        self.assertEqual(refund.state, 'paid')
        self.assertFalse(contract.advance_donation_lines)
        self.assertFalse(contract.disbursement_line_ids)
        self.assertEqual((contract.oc_balance, contract.oc_used_amount), (1000, 0))
        self.assertIn('taken back', contract.message_ids[:1].body)

    def test_refund_part_cash_part_contract(self):
        contract = self._contract(funded=400)
        order = self._send([(self.rice, 1, 300), (self.oil, 1, 300)],
                           [(self.ad_method, 400), (self.cash, 200)], contract)
        refund = self._refund(order)
        self._pay(refund, [(self.ad_method, -400), (self.cash, -200)])
        self.assertFalse(contract.advance_donation_lines)
        self.assertEqual(contract.oc_balance, 400)

    def test_partial_refund_refused(self):
        contract = self._contract(funded=1000)
        order = self._send([(self.rice, 1, 300), (self.oil, 1, 250)], [(self.ad_method, 550)], contract)
        refund = self._refund(order)
        refund.lines.filtered(lambda l: l.product_id == self.oil).write({'qty': 0})
        with self.assertRaises(UserError):
            refund._bn_check_refund_programs()

    def test_refund_of_closed_contract_blocked(self):
        contract = self._contract(funded=1000)
        order = self._send([(self.rice, 1, 300)], [(self.ad_method, 300)], contract)
        contract.with_user(self.manager).action_oc_close('season over')
        with self.assertRaisesRegex(UserError, 'closed'):
            self._refund(order)
        self.assertEqual(order.state, 'paid', 'the order is left as it was')
        contract.with_user(self.manager).action_oc_reopen('refund asked')
        refund = self._refund(order)
        self._pay(refund, [(self.ad_method, -300)])
        self.assertEqual(contract.oc_balance, 1000)

    def test_refund_frees_balance_for_credit(self):
        contract = self._contract(funded=300, credit_limit_active=True, credit_limit=500)
        first = self._send([(self.rice, 1, 200)], [(self.ad_method, 200)], contract)
        self._send([(self.oil, 1, 400)], [(self.ad_method, 400)], contract)
        self.assertEqual(contract.oc_credit_used, 300)
        self._pay(self._refund(first), [(self.ad_method, -200)])
        self.assertEqual((contract.oc_balance, contract.oc_credit_used), (0, 100),
                         'what the refund freed pays the credit first')

    def test_bounced_cheque_keeps_contract_part(self):
        contract = self._contract(funded=500)
        order = self._send([(self.rice, 1, 300)], [(self.ad_method, 300)], contract)
        order.with_context(bn_after_bounce=True)._bn_oc_reverse('cheque bounced')
        self.assertEqual(len(contract.advance_donation_lines), 1)

    # ------------------------------------------------------------------
    # OC8: close / reopen and credit recovery
    # ------------------------------------------------------------------
    def test_close_and_reopen(self):
        contract = self._contract(funded=300, credit_limit_active=True, credit_limit=500)
        self._send([(self.rice, 1, 500)], [(self.ad_method, 500)], contract)
        Contract = self.env['advance.donation']
        self.assertIn(contract, Contract.search([('oc_credit_used', '>', 0)]))
        self.assertNotIn(contract, Contract.search([('oc_credit_used', '=', 0)]))
        with self.assertRaises(AccessError):
            contract.with_user(self.cashier).action_oc_close('no')
        with self.assertRaises(UserError):
            contract.with_user(self.manager).action_oc_close('  ')
        wizard_action = contract.with_user(self.manager).action_open_oc_close_wizard()
        wizard = self.env['advance.donation.oc.close.wizard'].with_user(self.manager).with_context(
            wizard_action['context']).create({'remarks': 'donor moved'})
        wizard.action_confirm()
        self.assertTrue(contract.is_closed)
        self.assertEqual((contract.closed_by_id, contract.close_remarks), (self.manager, 'donor moved'))
        self.assertFalse(Contract.with_user(self.cashier).get_pos_open_contracts(self.donor.id))
        with self.assertRaises(UserError):
            contract.with_user(self.manager).action_oc_close('again')
        # credit still recovered on a closed contract
        receipt = Contract.env['advance.donation.receipt'].create(
            {'donor_id': self.donor.id, 'amount': 200, 'payment_type': 'cash'})
        receipt.action_paid()
        contract.allocate_payment(200, receipt.ids)
        self.assertEqual(contract.oc_credit_used, 0)
        self.assertNotIn(contract, Contract.search([('oc_credit_used', '>', 0)]))
        contract.with_user(self.manager).action_oc_reopen('new season')
        self.assertFalse(contract.is_closed or contract.closed_by_id or contract.close_remarks)
        self.assertTrue(Contract.with_user(self.cashier).get_pos_open_contracts(self.donor.id))

    # ------------------------------------------------------------------
    # OC9: statements
    # ------------------------------------------------------------------
    def test_statements_show_pos_orders(self):
        contract = self._contract(funded=500, credit_limit_active=True, credit_limit=500)
        order = self._send([(self.rice, 1, 700)], [(self.ad_method, 700)], contract)
        # donor statement: the receipt in, the POS order out (purpose POS Order), owed on credit
        data = self.env['advance.donation.statement.wizard'].get_statement_data(donor_id=self.donor.id)
        out = [l for l in data['lines'] if l['direction'] == 'out']
        self.assertEqual([(l['reference'], l['purpose'], l['amount_out']) for l in out],
                         [(order.pos_reference, 'POS Order', 700)])
        self.assertEqual(data['balance'], -200)
        # the contract's own statement
        html = self.env['ir.actions.report']._render_qweb_html(
            'bn_advance_donation.report_open_contract_statement', contract.ids)[0].decode()
        for text in ('Open Contract Statement', contract.name, order.pos_reference, 'OCP Rice', 'Settled in the POS'):
            self.assertIn(text, html)

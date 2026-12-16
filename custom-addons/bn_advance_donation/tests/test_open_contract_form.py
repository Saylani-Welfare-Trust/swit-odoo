# -*- coding: utf-8 -*-
from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestOpenContractForm(TransactionCase):
    """What the POS Open Contract form sends with the order: its lines are
    program lines (tagged), with remarks; the Register Name is kept on the
    order and on the contract's lines; the contract tells the form which
    products it gives (its category's), and a product outside them is noted."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        ref = env.ref
        ad_account = env['account.account'].create({
            'name': 'Advance Donation Liability OCF', 'code': 'ADLOCF', 'account_type': 'liability_current'})
        cash_journal = env['account.journal'].create({'name': 'OCF Cash', 'code': 'OCFC', 'type': 'cash'})
        cls.cash = env['pos.payment.method'].create({'name': 'OCF Cash', 'journal_id': cash_journal.id})
        cls.ad_method = env['pos.payment.method'].create({
            'name': 'Advance Donation', 'is_advance_donation': True, 'receivable_account_id': ad_account.id})
        cls.config = env['pos.config'].create({
            'name': 'OCF Counter', 'payment_method_ids': [(6, 0, (cls.cash | cls.ad_method).ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        product = lambda name: env['product.product'].create({  # noqa: E731
            'name': name, 'detailed_type': 'consu', 'available_in_pos': True, 'taxes_id': [(5,)]})
        cls.rice, cls.oil, cls.sugar = product('OCF Rice'), product('OCF Oil'), product('OCF Sugar')
        cls.donor_ac = env['product.product'].create({
            'name': 'OCF Donor A/c', 'detailed_type': 'service', 'available_in_pos': True, 'taxes_id': [(5,)],
            'property_account_income_id': ad_account.id})
        cls.donor_ac.product_tmpl_id.is_advance_donation = True
        cls.donor = env['res.partner'].create({'name': 'OCF Donor'})
        cls.open_category = env['advance.donation.category'].create({'name': 'OCF Any'})
        cls.ration_category = env['advance.donation.category'].create({'name': 'OCF Ration', 'category_lines': [
            (0, 0, {'product_id': cls.rice.id}), (0, 0, {'product_id': cls.oil.id})]})
        env.company.advance_donation_journal_id = env['account.journal'].create(
            {'name': 'OCF Bank', 'code': 'OCFB', 'type': 'bank', 'company_id': env.company.id})
        cls.cashier = env['res.users'].create({
            'name': 'OCF Cashier', 'login': 'ocf_cashier', 'all_nodes': True, 'groups_id': [
                (6, 0, [ref('base.group_user').id, ref('point_of_sale.group_pos_user').id,
                        ref('bn_advance_donation.advance_donation_pos_action_group').id])]})
        cls.n = 0

    def _contract(self, category, funded=1000):
        contract = self.env['advance.donation'].create({
            'donor_id': self.donor.id, 'category_id': category.id,
            'contract_type': 'open_contract', 'total_product_amount': 2000})
        contract.action_send_for_approval()
        contract.sudo().write({'state': 'approved', 'approved_date': fields.Datetime.now()})
        if funded:
            receipt = self.env['advance.donation.receipt'].create(
                {'donor_id': self.donor.id, 'amount': funded, 'payment_type': 'cash'})
            receipt.action_paid()
            contract.allocate_payment(funded, receipt.ids)
        return contract

    def _send(self, lines, payments, extra):
        """``lines``: (product, qty, price, program key, remarks)."""
        type(self).n += 1
        uid = '90031-001-%04d' % self.n
        date = fields.Datetime.to_string(fields.Datetime.now())
        total = sum(qty * price for _p, qty, price, _k, _r in lines)
        ui_lines = [[0, 0, {'product_id': product.id, 'qty': qty, 'price_unit': price,
                            'price_subtotal': qty * price, 'price_subtotal_incl': qty * price,
                            'discount': 0, 'tax_ids': [[6, 0, []]], 'bn_program': key,
                            'customer_note': remarks}] for product, qty, price, key, remarks in lines]
        ui = {'id': uid, 'to_invoice': False, 'data': {
            'name': 'Order %s' % uid, 'uid': uid, 'sequence_number': 1,
            'amount_paid': total, 'amount_total': total, 'amount_tax': 0, 'amount_return': 0,
            'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
            'partner_id': self.donor.id, 'user_id': self.env.uid, 'creation_date': date,
            'date_order': date, 'fiscal_position_id': False, 'lines': ui_lines, 'extra_data': extra,
            'statement_ids': [[0, 0, {'name': date, 'payment_method_id': method.id, 'amount': amount}]
                              for method, amount in payments]}}
        Order = self.env['pos.order']
        return Order.browse(Order.create_from_ui([ui])[0]['id'])

    def test_contract_tells_the_form_its_products(self):
        ration = self._contract(self.ration_category)
        anything = self._contract(self.open_category)
        listed = {c['id']: c for c in self.env['advance.donation'].with_user(self.cashier)
                  .get_pos_open_contracts(self.donor.id)}
        self.assertEqual(sorted(listed[ration.id]['product_ids']), sorted((self.rice | self.oil).ids))
        self.assertEqual(listed[anything.id]['product_ids'], [], 'no list: the form offers what the POS sells')
        kept = self.env['advance.donation'].with_user(self.cashier).bn_pos_oc_contracts(self.session.id)
        self.assertIn(self.rice.id, next(c for c in kept['contracts'] if c['id'] == ration.id)['product_ids'],
                      'kept on the POS for offline use too')

    def test_form_order_keeps_register_name_and_remarks(self):
        contract = self._contract(self.ration_category)
        order = self._send(
            [(self.rice, 2, 300, 'advance_donation_oc', 'Ward 3'), (self.oil, 1, 250, 'advance_donation_oc', '')],
            [(self.ad_method, 850)],
            {'advance_donation_oc': {'id': contract.id, 'name': contract.name, 'register_name': ' Ali Khan '}})
        self.assertEqual(order.advance_donation_id, contract)
        self.assertFalse(order.bn_program_issue)
        self.assertEqual(order.advance_donation_register_name, 'Ali Khan')
        lines = contract.advance_donation_lines.sorted('amount')
        self.assertEqual(lines.mapped('register_name'), ['Ali Khan', 'Ali Khan'])
        self.assertEqual(lines.mapped('amount'), [250, 600])
        self.assertIn('Ward 3', lines[1].description, 'the line remarks are kept on the contract line')
        self.assertEqual(set(order.lines.mapped('bn_program')), {'advance_donation_oc'})
        self.assertEqual(contract.oc_balance, 150)

    def test_product_outside_the_category_is_noted(self):
        contract = self._contract(self.ration_category)
        order = self._send([(self.sugar, 1, 100, 'advance_donation_oc', '')], [(self.ad_method, 100)],
                           {'advance_donation_oc': {'id': contract.id, 'name': contract.name}})
        # the goods were given: settled, and the order says why it is unusual
        self.assertEqual(contract.advance_donation_lines.product_id, self.sugar)
        self.assertIn('OCF Sugar', order.bn_program_issue or '')
        # a contract without a product list takes anything
        free = self._contract(self.open_category)
        order = self._send([(self.sugar, 1, 100, 'advance_donation_oc', '')], [(self.ad_method, 100)],
                           {'advance_donation_oc': {'id': free.id, 'name': free.name}})
        self.assertFalse(order.bn_program_issue)

    def test_deposit_from_form_keeps_register_name(self):
        contract = self._contract(self.open_category, funded=0)
        order = self._send([(self.donor_ac, 1, 700, 'advance_donation_oc_deposit', '')], [(self.cash, 700)],
                           {'advance_donation_oc_deposit': {'id': contract.id, 'name': contract.name,
                                                            'register_name': 'Late Father'}})
        self.assertEqual(order.advance_donation_deposit_id, contract)
        self.assertEqual(order.advance_donation_register_name, 'Late Father')
        self.assertEqual(contract.oc_balance, 700)

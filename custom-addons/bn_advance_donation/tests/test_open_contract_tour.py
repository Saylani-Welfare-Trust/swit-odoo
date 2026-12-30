# -*- coding: utf-8 -*-
from odoo import fields
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestOpenContractTour(HttpCase):
    """The cashier's whole flow in the POS screen: Actions > Advance
    Donation opens the Open Contract form; two products, a Register Name,
    Save, pay, validate; the server makes the contract's lines and the
    receipt names the contract."""

    def test_open_contract_in_pos(self):
        env = self.env
        ref = env.ref
        ad_account = env['account.account'].create({
            'name': 'OCT Advance Donation Liability', 'code': 'OCT001', 'account_type': 'liability_current'})
        cash_journal = env['account.journal'].create({'name': 'OCT Cash', 'code': 'OCTC', 'type': 'cash'})
        cash = env['pos.payment.method'].create({'name': 'OCT Cash', 'journal_id': cash_journal.id})
        ad_method = env['pos.payment.method'].create({
            'name': 'Advance Donation', 'is_advance_donation': True, 'receivable_account_id': ad_account.id})
        config = env['pos.config'].create({
            'name': 'OCT Counter', 'payment_method_ids': [(6, 0, (cash | ad_method).ids)]})
        products = env['product.product'].create([{
            'name': name, 'detailed_type': 'consu', 'available_in_pos': True, 'lst_price': price,
            'taxes_id': [(5,)]} for name, price in (('OCT Rice', 600), ('OCT Oil', 400))])
        donor_tag = ref('bn_profile_management.donor_partner_category', raise_if_not_found=False)
        donor = env['res.partner'].create({
            'name': 'OCT Donor', 'mobile': '3337770001', 'category_id': [(6, 0, donor_tag.ids)] if donor_tag else False})
        env.company.advance_donation_journal_id = env['account.journal'].create(
            {'name': 'OCT Bank', 'code': 'OCTB', 'type': 'bank', 'company_id': env.company.id})
        contract = env['advance.donation'].create({
            'donor_id': donor.id, 'category_id': env['advance.donation.category'].create({'name': 'OCT'}).id,
            'contract_type': 'open_contract', 'total_product_amount': 5000})
        contract.action_send_for_approval()
        contract.sudo().write({'state': 'approved', 'approved_date': fields.Datetime.now()})
        receipt = env['advance.donation.receipt'].create(
            {'donor_id': donor.id, 'amount': 3000, 'payment_type': 'cash'})
        receipt.action_paid()
        contract.allocate_payment(3000, receipt.ids)

        cashier = env['res.users'].create({
            'name': 'OCT Cashier', 'login': 'oct_cashier', 'password': 'oct_cashier', 'all_nodes': True,
            'groups_id': [(6, 0, [ref('base.group_user').id, ref('point_of_sale.group_pos_user').id,
                                  ref('bn_advance_donation.advance_donation_pos_action_group').id])]})
        config.with_user(cashier).open_ui()
        config.current_session_id.set_cashbox_pos(0, None)

        self.start_tour('/pos/ui?config_id=%d' % config.id, 'bn_advance_donation_open_contract',
                        login='oct_cashier', timeout=240)

        order = env['pos.order'].search([('session_id', '=', config.current_session_id.id)])
        self.assertEqual(len(order), 1)
        self.assertEqual(order.advance_donation_id, contract)
        self.assertFalse(order.bn_program_issue)
        self.assertEqual(order.payment_ids.payment_method_id, ad_method)
        lines = contract.advance_donation_lines
        self.assertEqual(sorted(lines.mapped('amount')), [400, 600])
        self.assertEqual(set(lines.mapped('register_name')), {'Ali Khan'})
        self.assertEqual(order.advance_donation_register_name, 'Ali Khan')
        self.assertIn('Ward 3', lines.filtered(lambda l: l.amount == 600).description)
        self.assertEqual(lines.pos_order_id, order)
        self.assertEqual((contract.oc_balance, contract.oc_used_amount), (2000, 1000))
        self.assertTrue(products)

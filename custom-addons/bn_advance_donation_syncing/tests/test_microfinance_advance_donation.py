# -*- coding: utf-8 -*-
from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMicrofinanceAdvanceDonation(TransactionCase):
    """One application, two products, two donors: one donor's donation funds the
    solar plates, another's the battery. Released on reject / remove, recorded
    as disbursed once the products are handed over."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env, ref = cls.env, cls.env.ref
        Product = env['product.product']
        cls.plate = Product.create({'name': 'Solar Plate AD', 'type': 'product', 'list_price': 30000,
                                   'is_microfinance': True})
        cls.battery = Product.create({'name': 'Battery AD', 'type': 'product', 'list_price': 40000,
                                     'is_microfinance': True})
        (cls.plate | cls.battery).product_tmpl_id.write({'is_advance_donation': True})
        cls.scheme = env['microfinance.scheme'].create({'name': 'Scheme AD', 'prefix': 'SAD/', 'multi_product': True,
                                                        'installment_type': 'monthly'})
        cls.line = env['microfinance.scheme.line'].create({
            'microfinance_scheme_id': cls.scheme.id, 'name': 'Solar AD', 'asset_type': 'movable_asset'})
        for product, sd, inst in ((cls.plate, 3000, 2700), (cls.battery, 4000, 3000)):
            env['loan.product.line'].create({
                'microfinance_scheme_line_id': cls.line.id, 'product_id': product.id, 'sd_amount': sd,
                'inst_amount': inst, 'installment_ids': [(0, 0, {'no_of_installment': 12})]})
        tags = [ref('bn_profile_management.donee_partner_category').id,
                ref('bn_profile_management.individual_partner_category').id,
                ref('bn_profile_management.microfinance_partner_category').id]
        cls.donee = env['res.partner'].create({'name': 'Loan Taker AD', 'mobile': '3021234567',
                                               'date_of_birth': '1990-01-01', 'category_id': [(6, 0, tags)]})
        cls.category = env['advance.donation.category'].create({'name': 'Cat MF AD'})
        Users = env['res.users'].with_context(no_reset_password=True)

        def user(login, *groups):
            group_ids = [ref(g, raise_if_not_found=False) for g in ('base.group_user',) + groups]
            return Users.create({'name': login, 'login': login, 'email': login + '@example.com', 'all_nodes': True,
                                 'groups_id': [(6, 0, [g.id for g in group_ids if g])]})
        cls.approver_1 = user('mf_ad_ap1', 'bn_advance_donation.group_adv_don_approval_1')
        cls.approver_2 = user('mf_ad_ap2', 'bn_advance_donation.group_adv_don_approval_2')
        cls.officer = user('mf_ad_user', 'bn_microfinance.microfinance_user_group')
        cls.hod = user('mf_ad_hod', 'bn_microfinance.microfinance_hod_group')

    def _donation(self, donor_name, product):
        donation = self.env['advance.donation'].create({
            'donor_id': self.env['res.partner'].create({'name': donor_name}).id,
            'category_id': self.category.id, 'contract_type': 'product', 'product_id': product.id,
            'amount_percentage': 100, 'total_no_of_product': 2})
        donation.compute_donation()
        donation.action_send_for_approval()
        donation.with_user(self.approver_1).action_approved()
        donation.with_user(self.approver_2).action_approved()
        self.assertEqual(donation.state, 'approved')
        return donation

    def _loan(self):
        return self.env['microfinance'].with_user(self.officer).create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': self.scheme.id,
            'microfinance_scheme_line_id': self.line.id,
            'product_line_ids': [(0, 0, {'product_id': self.plate.id, 'quantity': 2}),
                                 (0, 0, {'product_id': self.battery.id, 'quantity': 1})]})

    def _fund(self, product_line, donation):
        action = product_line.with_user(self.officer).action_select_advance_donation()
        wizard = self.env['advance.donation.wizard'].with_context(action['context']).create(
            {'advance_donation_id': donation.id})
        wizard.action_show_lines()

    def test_two_donors_fund_two_products(self):
        loan = self._loan()
        plates = loan.product_line_ids.filtered(lambda l: l.product_id == self.plate)
        battery = loan.product_line_ids.filtered(lambda l: l.product_id == self.battery)
        donor_a, donor_b = self._donation('Donor A', self.plate), self._donation('Donor B', self.battery)
        self._fund(plates, donor_a)
        self._fund(battery, donor_b)
        self.assertEqual(plates.advance_donation_id, donor_a)
        self.assertEqual(battery.advance_donation_id, donor_b)
        self.assertEqual(loan.advance_donation_ids, donor_a | donor_b)
        self.assertGreater(plates.advance_donation_amount, 0)
        self.assertLessEqual(plates.advance_donation_amount, plates.subtotal - plates.sd_amount)
        self.assertEqual(loan.advance_donation_amount,
                         plates.advance_donation_amount + battery.advance_donation_amount)
        self.assertTrue(plates.advance_donation_line_id.is_reserved)
        # a funded product cannot be swapped or removed, and is funded once
        with self.assertRaises(UserError):
            plates.with_user(self.officer).product_id = self.battery
        with self.assertRaises(UserError):
            plates.with_user(self.officer).unlink()
        with self.assertRaises(UserError):
            self._fund(plates, self._donation('Donor C', self.plate))

        # handed over: each donor's donation is recorded as disbursed for its product, once
        loan.no_of_installment_id = loan.installment_domain[:1]
        loan.sudo().write({'state': 'wfd', 'delivery_date': fields.Date.today()})
        loan.sudo()._complete_application()
        self.assertEqual(loan.state, 'done')
        Disbursement = self.env['advance.donation.disbursement.line']
        records = Disbursement.search([('microfinance_id', '=', loan.id)])
        self.assertEqual(records.advance_donation_id, donor_a | donor_b)
        self.assertEqual(sum(records.mapped('advance_amount')), loan.advance_donation_amount)
        loan.sudo()._register_advance_disbursements()
        self.assertEqual(Disbursement.search_count([('microfinance_id', '=', loan.id)]), 2, 'recorded once')

    def test_remove_and_reject_release_the_donation(self):
        loan = self._loan()
        plates = loan.product_line_ids.filtered(lambda l: l.product_id == self.plate)
        battery = loan.product_line_ids.filtered(lambda l: l.product_id == self.battery)
        donor_a, donor_b = self._donation('Donor A2', self.plate), self._donation('Donor B2', self.battery)
        self._fund(plates, donor_a)
        donation_line = plates.advance_donation_line_id
        plates.with_user(self.officer).action_remove_advance_donation()
        self.assertFalse(plates.advance_donation_id)
        self.assertFalse(donation_line.is_reserved)
        self.assertEqual(loan.advance_donation_amount, 0)

        self._fund(battery, donor_b)
        donation_line = battery.advance_donation_line_id
        loan.no_of_installment_id = loan.installment_domain[:1]
        loan.with_user(self.officer).action_move_to_hod()
        loan.with_user(self.hod).write({'hod_remarks': 'not eligible'})
        loan.with_user(self.hod).action_reject()
        self.assertEqual(loan.state, 'reject')
        self.assertFalse(battery.advance_donation_id, 'a rejected application gives the money back')
        self.assertFalse(donation_line.is_reserved)

    def test_donation_removed_in_member_approval_updates_the_plan(self):
        """The advance donation can still change in Member Approval: the loan's
        amount and installments follow it until the Member approves."""
        loan = self._loan()
        plates = loan.product_line_ids.filtered(lambda l: l.product_id == self.plate)
        self._fund(plates, self._donation('Donor M', self.plate))
        loan.no_of_installment_id = loan.installment_domain[:1]
        loan.with_user(self.officer).action_move_to_hod()
        loan.with_user(self.hod).action_move_to_member()
        self.assertEqual(loan.state, 'mem_approve')
        funded = (loan.total_amount, loan.installment_amount)
        donated = loan.advance_donation_amount
        self.assertGreater(donated, 0)
        plates.sudo().action_remove_advance_donation()
        self.env.flush_all()
        self.assertEqual(loan.advance_donation_amount, 0)
        self.assertAlmostEqual(loan.total_amount, funded[0] + donated, 2)
        self.assertAlmostEqual(loan.installment_amount, loan.total_amount / loan.installment_period, 2)
        self.assertGreater(loan.installment_amount, funded[1])

    def test_donation_statement_lists_funded_products(self):
        """The Donation Statement of a donor whose donation funds a Microfinance
        product: it opens (it failed on the application's old single link) and
        shows the product under the application's number, once."""
        loan = self._loan()
        plates = loan.product_line_ids.filtered(lambda l: l.product_id == self.plate)
        donor_a = self._donation('Donor Statement', self.plate)
        self._fund(plates, donor_a)
        Statement = self.env['advance.donation.statement.wizard']

        def microfinance_rows():
            data = Statement.get_statement_data(donor_id=donor_a.donor_id.id)
            return [row for row in data['lines'] if row.get('purpose') == 'Microfinance']
        rows = microfinance_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['reference'], loan.display_name)
        self.assertEqual(rows[0]['amount_out'], plates.advance_donation_amount)
        self.assertIn(self.plate.display_name, rows[0]['description'])
        # another donor's statement does not show it
        other = self._donation('Donor Other', self.battery)
        self.assertFalse([row for row in Statement.get_statement_data(donor_id=other.donor_id.id)['lines']
                          if row.get('purpose') == 'Microfinance'])

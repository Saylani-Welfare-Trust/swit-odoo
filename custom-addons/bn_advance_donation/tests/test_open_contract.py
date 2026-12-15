# -*- coding: utf-8 -*-
import importlib.util
import os

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestOpenContract(TransactionCase):
    """Open contract settled in the POS: no product, no computed lines,
    funded by receipts, with an optional credit limit."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.product = cls.env['product.product'].create(
            {'name': 'Ration OC', 'list_price': 400, 'is_advance_donation': True})
        cls.category = cls.env['advance.donation.category'].create({'name': 'Cat OC'})
        cls.donor = cls.env['res.partner'].create({'name': 'Donor OC'})
        cls.env.company.advance_donation_journal_id = cls.env['account.journal'].create(
            {'name': 'AD OC Bank', 'code': 'ADOC', 'type': 'bank', 'company_id': cls.env.company.id})
        Users = cls.env['res.users']
        categories = ({'allowed_product_category_ids': [(6, 0, cls.product.categ_id.ids)]}
                      if 'allowed_product_category_ids' in Users._fields else {})

        def user(login, *groups):
            return Users.create(dict(categories, name=login, login=login, all_nodes=True, groups_id=[
                (6, 0, [ref('base.group_user').id] + [ref(g).id for g in groups])]))
        cls.user = user('oc_user', 'bn_advance_donation.group_adv_don_menu')
        cls.manager = user('oc_manager', 'bn_advance_donation.group_adv_don_menu',
                           'bn_advance_donation.group_adv_don_manager')
        cls.approver_1 = user('oc_ap1', 'bn_advance_donation.group_adv_don_approval_1')
        cls.approver_2 = user('oc_ap2', 'bn_advance_donation.group_adv_don_approval_2')

    def _contract(self, **vals):
        return self.env['advance.donation'].with_user(self.user).create(dict({
            'donor_id': self.donor.id, 'category_id': self.category.id,
            'contract_type': 'open_contract', 'total_product_amount': 1000}, **vals))

    def _approve(self, contract):
        contract.action_send_for_approval()
        contract.with_user(self.approver_1).action_approved()
        contract.with_user(self.approver_2).action_approved()
        self.assertEqual(contract.state, 'approved')
        return contract

    def _receipt(self, amount):
        receipt = self.env['advance.donation.receipt'].create(
            {'donor_id': self.donor.id, 'amount': amount, 'payment_type': 'cash'})
        receipt.action_paid()
        return receipt

    def _settle(self, contract, amount):
        """What the POS settlement makes: a line using the balance, the rest on credit."""
        paid = min(max(contract.oc_balance, 0.0), amount)
        return self.env['advance.donation.lines'].with_context(ad_oc_pos_settlement=True).create({
            'advance_donation_id': contract.id, 'product_id': self.product.id, 'amount': amount,
            'paid_amount': paid, 'remaining_amount': amount - paid, 'is_disbursed': True})

    def test_master_has_no_product_and_no_computed_lines(self):
        contract = self._contract(product_id=self.product.id, service_charges=True)
        self.assertTrue(contract.is_pos_open_contract)
        self.assertFalse(contract.product_id, 'no product on an open contract')
        self.assertFalse(contract.service_charges)
        contract.write({'product_id': self.product.id})
        self.assertFalse(contract.product_id, 'whatever is sent')
        with self.assertRaises(UserError):
            contract.compute_donation()
        with self.assertRaises(UserError, msg='lines come from the POS only'):
            self.env['advance.donation.lines'].with_user(self.user).create(
                {'advance_donation_id': contract.id, 'product_id': self.product.id, 'amount': 10})
        # approved without lines, with a contract amount
        self._approve(contract)
        self.assertFalse(contract.advance_donation_lines)

        no_amount = self._contract(total_product_amount=0)
        with self.assertRaises(UserError):
            no_amount.action_send_for_approval()

    def test_switching_type_keeps_other_contracts(self):
        quantity = self.env['advance.donation'].with_user(self.user).create({
            'donor_id': self.donor.id, 'category_id': self.category.id, 'contract_type': 'product',
            'product_id': self.product.id, 'amount_percentage': 100, 'total_no_of_product': 1})
        contract = self._contract()
        (quantity | contract).write({'product_id': self.product.id})
        self.assertEqual(quantity.product_id, self.product)
        self.assertFalse(contract.product_id)
        quantity.write({'contract_type': 'open_contract'})
        self.assertTrue(quantity.is_pos_open_contract)
        self.assertFalse(quantity.product_id)

    def test_legacy_contract_keeps_its_line(self):
        legacy = self._contract(product_id=self.product.id, is_legacy_open_contract=True)
        self.assertFalse(legacy.is_pos_open_contract)
        self.assertEqual(legacy.product_id, self.product)
        legacy.compute_donation()
        self.assertEqual(len(legacy.advance_donation_lines), 1)

    def test_funding_balance_and_cancel(self):
        contract = self._approve(self._contract())
        first, second = self._receipt(600), self._receipt(700)
        contract.allocate_payment(800, (first | second).ids)
        self.assertEqual(contract.oc_funded_amount, 800)
        self.assertEqual(contract.oc_balance, 800)
        self.assertEqual(first.remaining_amount, 0)
        self.assertEqual(second.remaining_amount, 500)
        with self.assertRaises(UserError, msg='above the contract amount'):
            contract.allocate_payment(300, second.ids)

        self._settle(contract, 300)
        self.assertEqual((contract.oc_used_amount, contract.oc_balance, contract.oc_available), (300, 500, 500))
        self.assertEqual(contract._oc_check_amount(500)['status'], 'ok')
        self.assertEqual(contract._oc_check_amount(501)['status'], 'block', 'no credit when credit is off')

        # cancel gives back the unused 500, the last receipt first
        contract.action_cancel_payment()
        self.assertEqual(contract.oc_balance, 0)
        self.assertEqual(contract.oc_funded_amount, 300)
        self.assertEqual(second.remaining_amount, 700)
        self.assertEqual(first.remaining_amount, 300)
        self.assertEqual(contract.donation_slip_ids, first)
        payment = self.env['account.payment'].search([('ref', '=', 'Cancelled payment for %s' % contract.name)])
        self.assertEqual(payment.amount, 500)
        with self.assertRaises(UserError):
            contract.action_cancel_payment()

    def test_credit_limit_warns_then_blocks_and_is_paid_back(self):
        contract = self._approve(self._contract(credit_limit_active=True, credit_limit=300))
        contract.allocate_payment(200, self._receipt(200).ids)
        check = contract._oc_check_amount(150)
        self.assertEqual(check['status'], 'ok')
        check = contract._oc_check_amount(450)
        self.assertEqual(check['status'], 'warn')
        self.assertIn('on credit', check['message'])
        self.assertEqual(contract._oc_check_amount(501)['status'], 'block')

        line = self._settle(contract, 450)
        self.assertEqual((line.paid_amount, line.remaining_amount), (200, 250))
        self.assertEqual((contract.oc_balance, contract.oc_credit_used, contract.oc_available), (0, 250, 50))
        self.assertEqual(contract._oc_check_amount(60)['status'], 'block')

        # the next receipt pays the credit back first
        contract.allocate_payment(300, self._receipt(300).ids)
        self.assertEqual((line.paid_amount, line.remaining_amount), (450, 0))
        self.assertEqual(line.state, 'paid')
        self.assertEqual((contract.oc_credit_used, contract.oc_balance), (0, 50))

    def test_credit_limit_rights_and_values(self):
        contract = self._contract()
        contract.write({'credit_limit_active': True, 'credit_limit': 100})
        with self.assertRaises(UserError):
            contract.write({'credit_limit': 0})
        with self.assertRaises(UserError):
            contract.write({'credit_limit_active': False, 'credit_limit': -1})
        self._approve(contract)
        with self.assertRaises(AccessError, msg='only managers once sent for approval'):
            contract.with_user(self.user).write({'credit_limit': 200})
        contract.with_user(self.manager).write({'credit_limit': 200})
        self.assertEqual(contract.credit_limit, 200)

    def test_upgrade_flags_existing_open_contracts_as_legacy(self):
        old = self._contract(product_id=self.product.id)
        # an open contract as it was before the upgrade
        self.env.cr.execute("UPDATE advance_donation SET product_id = %s WHERE id = %s", (self.product.id, old.id))
        old.invalidate_recordset()
        path = os.path.join(os.path.dirname(__file__), '..', 'migrations', '17.0.1.5.0',
                            'post-10-legacy-open-contracts.py')
        spec = importlib.util.spec_from_file_location('oc_legacy', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, '17.0.1.4.24')
        old.invalidate_recordset()
        self.assertTrue(old.is_legacy_open_contract)
        self.assertFalse(old.is_pos_open_contract)
        self.assertEqual(old.product_id, self.product, 'its product is kept')

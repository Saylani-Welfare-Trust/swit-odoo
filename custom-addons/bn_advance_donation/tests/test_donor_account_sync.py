# -*- coding: utf-8 -*-
from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestDonorAccountSync(TransactionCase):
    """Old POS orders with a Donor A/c line and no advance donation receipt
    get it from the Sync Donor A/c action: cash, cleared cheque and bank."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        income = env['account.account'].create({'name': 'DAS Donor Ac', 'code': 'DAS001', 'account_type': 'income'})
        cls.cash = env['pos.payment.method'].create({
            'name': 'DAS Cash', 'journal_id': env['account.journal'].create(
                {'name': 'DAS Cash', 'code': 'DASC', 'type': 'cash'}).id})
        cls.bank = env['pos.payment.method'].create({
            'name': 'DAS QR', 'journal_id': env['account.journal'].create(
                {'name': 'DAS QR Bank', 'code': 'DASQ', 'type': 'bank'}).id})
        cls.cheque_method = env['pos.payment.method'].create({
            'name': 'DAS Cheque', 'journal_id': env['account.journal'].create(
                {'name': 'DAS Cheque Bank', 'code': 'DASK', 'type': 'bank'}).id})
        cls.config = env['pos.config'].create({'name': 'DAS Counter', 'payment_method_ids': [
            (6, 0, (cls.cash | cls.bank | cls.cheque_method).ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        # named Donor A/c, its Is Advance Donation box never ticked
        cls.donor_ac = env['product.product'].create({
            'name': ' Donor  A/C ', 'detailed_type': 'service', 'available_in_pos': True, 'taxes_id': [(5,)],
            'property_account_income_id': income.id})
        cls.rice = env['product.product'].create({
            'name': 'DAS Rice', 'detailed_type': 'consu', 'available_in_pos': True, 'taxes_id': [(5,)]})
        cls.donor = env['res.partner'].create({'name': 'DAS Donor'})
        cls.n = 0

    def _send(self, lines, payments, **data):
        type(self).n += 1
        uid = '90031-001-%04d' % self.n
        date = fields.Datetime.to_string(fields.Datetime.now())
        total = sum(qty * price for _p, qty, price in lines)
        ui = {'id': uid, 'to_invoice': False, 'data': dict({
            'name': 'Order %s' % uid, 'uid': uid, 'sequence_number': 1,
            'amount_paid': total, 'amount_total': total, 'amount_tax': 0, 'amount_return': 0,
            'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
            'partner_id': self.donor.id, 'user_id': self.env.uid, 'creation_date': date,
            'date_order': date, 'fiscal_position_id': False, 'extra_data': False,
            'lines': [[0, 0, {'product_id': product.id, 'qty': qty, 'price_unit': price,
                              'price_subtotal': qty * price, 'price_subtotal_incl': qty * price,
                              'discount': 0, 'tax_ids': [[6, 0, []]]}] for product, qty, price in lines],
            'statement_ids': [[0, 0, {'name': date, 'payment_method_id': method.id, 'amount': amount}]
                              for method, amount in payments]}, **data)}
        Order = self.env['pos.order']
        return Order.browse(Order.create_from_ui([ui])[0]['id'])

    def _receipts(self, order):
        return self.env['advance.donation.receipt'].search([('pos_order_id', '=', order.id)])

    def _as_old_order(self, order):
        """An order from before the receipts were made: it has none."""
        receipts = self._receipts(order)
        receipts.write({'state': 'draft'})
        receipts.unlink()
        return order

    def test_cash_order_by_product_name(self):
        order = self._send([(self.donor_ac, 1, 700), (self.rice, 2, 50)], [(self.cash, 800)])
        self.assertEqual(self._receipts(order).mapped('amount'), [700],
                         'a Donor A/c product without the box ticked makes its receipt when the order is saved')
        self._as_old_order(order)

        self.env['pos.order'].browse(order.ids).action_sync_donor_account_receipts()
        receipt = self._receipts(order)
        self.assertRecordValues(receipt, [{
            'amount': 700, 'product_id': self.donor_ac.id, 'donor_id': self.donor.id, 'payment_type': 'cash',
            'state': 'paid', 'pos_reference': order.pos_reference, 'pos_session_id': self.session.id,
            'date': fields.Date.context_today(order, order.date_order)}])

        order.action_sync_donor_account_receipts()
        self.assertEqual(self._receipts(order), receipt, 'synced twice: one receipt')

    def test_cheque_and_bank_orders(self):
        pending = self._send([(self.donor_ac, 1, 300)], [(self.cheque_method, 300)],
                             cheque_number='DAS-CHQ-1', bank_name='DAS Bank', cheque_date='2026-12-01')
        cleared = self._send([(self.donor_ac, 1, 400)], [(self.cheque_method, 400)],
                             cheque_number='DAS-CHQ-2', bank_name='DAS Bank', cheque_date='2026-12-02')
        qr = self._send([(self.donor_ac, 1, 500)], [(self.bank, 500)], cheque_number='QR-1', qr_code='QR-1')
        self.assertTrue(pending.pos_cheque_id and cleared.pos_cheque_id)
        self.assertFalse(qr.pos_cheque_id)
        # cleared before its receipts were made when a cheque is cleared
        cleared.pos_cheque_id.sudo().state = 'clear'
        orders = pending | cleared | qr
        self.assertFalse(self.env['advance.donation.receipt'].search([('pos_order_id', 'in', orders.ids)]))

        orders.action_sync_donor_account_receipts()
        self.assertFalse(self._receipts(pending), 'made when treasury clears the cheque')
        self.assertRecordValues(self._receipts(cleared), [{
            'amount': 400, 'payment_type': 'cheque', 'cheque_number': 'DAS-CHQ-2',
            'cheque_date': fields.Date.to_date('2026-12-02'), 'state': 'paid'}])
        self.assertRecordValues(self._receipts(qr), [{'amount': 500, 'payment_type': 'directdeposit', 'state': 'paid'}])

        # clearing the cheque later does not make a second receipt
        cleared.pos_cheque_id._create_advance_donation_receipts()
        self.assertEqual(len(self._receipts(cleared)), 1)

    def test_skips_linked_and_given_back(self):
        legacy = self._as_old_order(self._send([(self.donor_ac, 1, 100)], [(self.cash, 100)]))
        old_receipt = self.env['advance.donation.receipt'].create(
            {'donor_id': self.donor.id, 'amount': 100, 'payment_type': 'cash'})
        legacy.source_document = old_receipt.name  # made by the payment screen before the order was saved
        undone = self._as_old_order(self._send([(self.donor_ac, 1, 200)], [(self.cash, 200)]))
        undone.bn_programs_undone = True  # refunded

        result = (legacy | undone).action_sync_donor_account_receipts()
        self.assertFalse(self._receipts(legacy))
        self.assertFalse(self._receipts(undone))
        self.assertIn('already has its receipt', result['params']['message'])

    def test_managers_only(self):
        user = new_test_user(self.env, 'das_user', groups='base.group_user,point_of_sale.group_pos_user')
        with self.assertRaises(AccessError):
            self.env['pos.order'].with_user(user).action_sync_donor_account_receipts()
        action = self.env.ref('bn_advance_donation.action_sync_donor_account_receipts')
        self.assertEqual(action.groups_id, self.env.ref('bn_advance_donation.group_adv_don_manager'))

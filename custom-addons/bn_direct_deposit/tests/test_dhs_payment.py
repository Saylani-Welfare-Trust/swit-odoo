# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDirectDepositPaysHomeService(TransactionCase):
    """A Donation Home Service loaded on the POS and paid by Direct Deposit:
    the deposit is linked to it, the service is Paid once Treasury clears the
    deposit (not before), and its products leave from the Gate In location
    (DHS POS), not a second time from the branch stock."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.donor = cls.env['res.partner'].create({'name': 'DHS DD Donor'})
        cls.bank = cls.env['account.journal'].search([('type', '=', 'bank')], limit=1) or \
            cls.env['account.journal'].create({'name': 'DHS DD Bank', 'code': 'DHDB', 'type': 'bank'})
        cls.service = cls.env['product.product'].create({'name': 'DHS Pickup T', 'detailed_type': 'service', 'list_price': 300})
        cls.goods = cls.env['product.product'].create({'name': 'DHS Ration T', 'detailed_type': 'product', 'list_price': 1000})
        # the test database has no chart of accounts: the invoice step is not
        # what is checked here, the service and the stock moves are
        patcher = patch.object(type(cls.env['direct.deposit']), '_create_invoice', lambda self: None)
        patcher.start()
        cls.addClassCleanup(patcher.stop)

    def _service(self, product, qty=1):
        return self.env['donation.home.service'].create({
            'donor_id': self.donor.id, 'address': 'Street T', 'state': 'gate_in',
            'donation_home_service_line_ids': [(0, 0, {'product_id': product.id, 'quantity': qty, 'amount': product.list_price})]})

    def _deposit(self, dhs, product, ref, qty=1):
        result = self.env['direct.deposit'].create_dd_record({
            'donor_id': self.donor.id, 'transaction_ref': ref, 'bank_id': self.bank.id,
            'source_request_type': 'Donation Home Service', 'source_request_no': dhs.name,
            'order_lines': [{'product_id': product.id, 'quantity': qty, 'price': product.list_price}]})
        self.assertEqual(result['status'], 'success', result)
        return self.env['direct.deposit'].browse(result['id'])

    def test_cleared_deposit_marks_service_paid(self):
        dhs = self._service(self.service)
        deposit = self._deposit(dhs, self.service, 'DHS-DD-1')
        self.assertEqual(deposit._paid_services(), dhs)
        self.assertEqual(dhs.state, 'gate_in', 'not paid before the money is cleared')
        deposit.action_clear()
        self.assertEqual((deposit.state, dhs.state), ('clear', 'paid'))
        # paid once: a second deposit for it is refused
        result = self.env['direct.deposit'].create_dd_record({
            'donor_id': self.donor.id, 'transaction_ref': 'DHS-DD-2', 'bank_id': self.bank.id,
            'source_request_type': 'Donation Home Service', 'source_request_no': dhs.name,
            'order_lines': [{'product_id': self.service.id, 'quantity': 1, 'price': 300}]})
        self.assertEqual(result['status'], 'error')

    def test_service_goods_leave_from_gate_in(self):
        gate_in = self.env.ref('bn_donation_home_service.gate_in_location')
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
        Quant = self.env['stock.quant']
        Quant._update_available_quantity(self.goods, gate_in, 2)
        Quant._update_available_quantity(self.goods, warehouse.lot_stock_id, 5)
        dhs = self._service(self.goods, qty=2)
        deposit = self._deposit(dhs, self.goods, 'DHS-DD-3', qty=2)
        deposit.action_clear()
        self.assertEqual(dhs.state, 'paid')
        self.assertEqual(self.goods.with_context(location=gate_in.id).qty_available, 0, 'delivered from Gate In')
        self.assertEqual(self.goods.with_context(location=warehouse.lot_stock_id.id).qty_available, 5,
                         'the branch stock is not taken a second time')

    def test_cancelled_service_stays_cancelled(self):
        dhs = self._service(self.service)
        deposit = self._deposit(dhs, self.service, 'DHS-DD-4')
        dhs.state = 'cancel'
        deposit.action_clear()
        self.assertEqual(dhs.state, 'cancel')

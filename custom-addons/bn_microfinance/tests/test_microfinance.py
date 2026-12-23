# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger



def _with_stock_scope(user):
    """Like a configured user (bn_stock_location scope): every Branch / Site
    (warehouse, location) and product category of the test database."""
    if 'all_nodes' in user._fields:
        env = user.env
        user.write({
            'all_nodes': True,
            'allowed_product_category_ids': [(6, 0, env['product.category'].search([]).ids)],
        })
    return user

@tagged('post_install', '-at_install')
class TestMicrofinance(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        ref = env.ref
        company = env.company
        Account = env['account.account']
        expense = Account.search([('account_type', '=', 'expense'), ('company_id', '=', company.id)], limit=1)
        Product = env['product.product']
        cls.cash_product = Product.create({'name': 'Cash Loan T', 'type': 'service', 'list_price': 50000,
                                           'is_microfinance': True, 'property_account_expense_id': expense.id})
        cls.bike = Product.create({'name': 'Bike T', 'type': 'product', 'list_price': 120000, 'is_microfinance': True})
        cls.warehouse = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
        env['stock.quant']._update_available_quantity(cls.bike, cls.warehouse.lot_stock_id, 2)
        cls.scheme = env['microfinance.scheme'].create({'name': 'Scheme T', 'prefix': 'ST/', 'installment_type': 'monthly'})
        SchemeLine = env['microfinance.scheme.line']
        cls.cash_line = SchemeLine.create({'microfinance_scheme_id': cls.scheme.id, 'name': 'Cash', 'asset_type': 'cash'})
        cls.bike_line = SchemeLine.create({'microfinance_scheme_id': cls.scheme.id, 'name': 'Bike', 'asset_type': 'movable_asset'})
        ProductLine = env['loan.product.line']
        cls.cash_product_line = ProductLine.create({
            'microfinance_scheme_line_id': cls.cash_line.id, 'product_id': cls.cash_product.id, 'sd_amount': 5000,
            'inst_amount': 3750, 'installment_ids': [(0, 0, {'no_of_installment': 12})]})
        cls.bike_product_line = ProductLine.create({
            'microfinance_scheme_line_id': cls.bike_line.id, 'product_id': cls.bike.id, 'sd_amount': 20000,
            'inst_amount': 10000, 'installment_ids': [(0, 0, {'no_of_installment': 10})]})
        tags = [ref('bn_profile_management.donee_partner_category').id,
                ref('bn_profile_management.individual_partner_category').id,
                ref('bn_profile_management.microfinance_partner_category').id]
        cls.donee = env['res.partner'].create({'name': 'Loan Taker T', 'mobile': '3029876543', 'date_of_birth': '1990-01-01',
                                               'category_id': [(6, 0, tags)]})

        def user(login, *groups):
            return _with_stock_scope(env['res.users'].create({'name': login, 'login': login, 'groups_id': [
                (6, 0, [ref('base.group_user').id] + [ref(g).id for g in groups])]}))
        group = 'bn_microfinance.microfinance_%s_group'
        cls.user = user('mf_t_user', group % 'user')
        cls.hod = user('mf_t_hod', group % 'hod')
        cls.member = user('mf_t_member', group % 'member')
        cls.recovery = user('mf_t_recovery', group % 'recovery')
        cls.write_off_1 = user('mf_t_wo1', 'bn_microfinance.microfinance_write_off_approval_1_group')
        cls.write_off_2 = user('mf_t_wo2', 'bn_microfinance.microfinance_write_off_approval_2_group')
        cls.cashier = user('mf_t_pos', group % 'pos_action')
        cls.auditor = user('mf_t_audit', group % 'audit')
        cls.storekeeper = user('mf_t_stock', 'stock.group_stock_user')
        cls.accountant = user('mf_t_acc', 'account.group_account_invoice')

    def _loan(self, scheme_line, product_line):
        loan = self.env['microfinance'].with_user(self.user).create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': self.scheme.id,
            'microfinance_scheme_line_id': scheme_line.id, 'product_id': product_line.product_id.id})
        loan.no_of_installment_id = product_line.installment_ids
        loan.action_move_to_hod()
        loan.with_user(self.hod).action_move_to_member()
        loan.with_user(self.member).action_approve()
        loan.action_sd_slip()
        Installment = self.env['microfinance.installment'].with_user(self.cashier)
        result = Installment.create_microfinance_security_deposit(
            {'microfinance_request_no': loan.name, 'amount': loan.security_deposit})
        self.assertEqual(result['status'], 'success')
        loan.write({'sd_slip_id': result['deposit_id'], 'delivery_date': fields.Date.today()})
        return loan

    def _set_overdue(self, line, days):
        """Move the due date of an installment the given number of days before today."""
        line.sudo().due_date = fields.Date.today() - timedelta(days=days)

    def test_send_for_recovery_needs_installment_unpaid_over_60_days(self):
        loan = self._loan(self.cash_line, self.cash_product_line)
        loan.action_move_to_treasury()
        loan.sudo()._complete_application()
        self.assertEqual(loan.state, 'done')
        self.assertFalse(loan.can_send_to_recovery)
        with self.assertRaises(UserError):
            loan.action_send_to_recovery()

        last, before_last = loan.microfinance_line_ids[-1], loan.microfinance_line_ids[-2]
        self._set_overdue(last, 60)
        self.assertFalse(loan.can_send_to_recovery, 'exactly 60 days overdue is not enough')
        self._set_overdue(last, 61)
        self.assertTrue(loan.can_send_to_recovery)

        last.sudo().write({'paid_amount': last.amount, 'state': 'paid'})
        self.assertFalse(loan.can_send_to_recovery, 'a paid installment does not count')

        self._set_overdue(before_last, 61)
        self.assertTrue(loan.can_send_to_recovery)
        loan.action_send_to_recovery()
        self.assertEqual(loan.state, 'in_recovery')

    def test_send_several_loans_for_recovery(self):
        loans = self.env['microfinance']
        for _i in range(2):
            loan = self._loan(self.cash_line, self.cash_product_line)
            loan.action_move_to_treasury()
            loan.sudo()._complete_application()
            loans |= loan
        overdue, recent = loans
        self._set_overdue(overdue.microfinance_line_ids[-1], 61)
        self._set_overdue(recent.microfinance_line_ids[-1], 20)

        # one loan not overdue long enough: none is sent, and the error names it
        with self.assertRaises(ValidationError) as error:
            loans.action_send_to_recovery()
        self.assertIn('%s - 20 day(s) overdue' % recent.name, str(error.exception))
        self.assertNotIn('%s - ' % overdue.name, str(error.exception))
        self.assertEqual(loans.mapped('state'), ['done', 'done'])

        self._set_overdue(recent.microfinance_line_ids[-1], 61)
        loans.action_send_to_recovery()
        self.assertEqual(loans.mapped('state'), ['in_recovery', 'in_recovery'])
        self.assertTrue(all(loans.mapped('in_recovery')))
        self.assertEqual(len(overdue.microfinance_recovery_line_ids), len(overdue.microfinance_line_ids))

    def test_approval_roles(self):
        loan = self.env['microfinance'].with_user(self.user).create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': self.scheme.id,
            'microfinance_scheme_line_id': self.cash_line.id, 'product_id': self.cash_product.id})
        loan.no_of_installment_id = self.cash_product_line.installment_ids
        with self.assertRaises(AccessError):
            loan.action_approve()
        with self.assertRaises(UserError):
            loan.write({'state': 'approve'})
        loan.action_move_to_hod()
        with self.assertRaises(AccessError):
            loan.action_move_to_member()
        loan.with_user(self.hod).action_move_to_member()
        loan.sudo().mem_remarks = 'check again'
        with self.assertRaises(AccessError):
            loan.with_user(self.hod).action_revert()
        loan.with_user(self.member).action_revert()
        self.assertEqual(loan.state, 'hod_approve')

    def test_cash_loan(self):
        loan = self.env['microfinance'].with_user(self.user).create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': self.scheme.id,
            'microfinance_scheme_line_id': self.cash_line.id, 'product_id': self.cash_product.id})
        loan.no_of_installment_id = self.cash_product_line.installment_ids
        loan.action_move_to_hod()
        loan.with_user(self.hod).action_move_to_member()
        loan.with_user(self.member).action_approve()
        loan.action_sd_slip()
        loan.sudo().delivery_date = fields.Date.today()
        with self.assertRaises(ValidationError):
            loan.action_move_to_treasury()  # security deposit not received yet
        Installment = self.env['microfinance.installment'].with_user(self.cashier)
        self.assertEqual(Installment.create_microfinance_security_deposit(
            {'microfinance_request_no': loan.name, 'amount': 1})['status'], 'error')
        result = Installment.create_microfinance_security_deposit({'microfinance_request_no': loan.name, 'amount': 5000})
        self.assertEqual(result['status'], 'success')
        loan.sd_slip_id = result['deposit_id']
        loan.action_move_to_treasury()
        bill = loan.sudo().bill_ids  # the loan officer has no accounting rights
        self.assertEqual(bill.amount_total, loan.total_amount, 'no tax on the loan amount')

        with self.assertRaises(UserError):
            loan.action_move_to_done()  # not disbursed: its bill is not paid
        bill = bill.with_user(self.accountant)
        bill.action_post()
        with self.assertRaises(UserError):
            loan.action_move_to_done()  # posted, still unpaid
        Register = self.env['account.payment.register'].with_user(self.accountant)
        # another bill paid with the loan's name as memo does not complete it
        other = self.env['account.move'].with_user(self.accountant).create({
            'move_type': 'in_invoice', 'partner_id': self.donee.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [(0, 0, {'name': 'Other', 'quantity': 1, 'price_unit': 10, 'tax_ids': [(5, 0, 0)]})]})
        other.action_post()
        Register.with_context(active_model='account.move', active_ids=other.ids).create(
            {'communication': loan.name}).action_create_payments()
        self.assertEqual(loan.state, 'treasury')
        # a partial payment of the loan's bill neither
        Register.with_context(active_model='account.move', active_ids=bill.ids).create(
            {'amount': bill.amount_total / 2}).action_create_payments()
        self.assertEqual(loan.state, 'treasury')
        # paid in full: done
        Register.with_context(active_model='account.move', active_ids=bill.ids).create({}).action_create_payments()
        self.assertEqual(loan.state, 'done')
        # the loan with its bill opens for Microfinance staff (no accounting rights)
        for user in (self.user, self.hod, self.member):
            Loan = self.env['microfinance'].with_user(user)
            arch = Loan.get_views([(False, 'form')])['views']['form']['arch']
            self.assertNotIn('name="bill_ids"', arch)
            self.env.invalidate_all()
            Loan.browse(loan.id).web_read({'state': {}, 'microfinance_line_ids': {'fields': {'amount': {}}}})
        self.assertEqual(len(loan.microfinance_line_ids), 12)
        self.assertAlmostEqual(sum(loan.microfinance_line_ids.mapped('amount')), loan.total_amount)
        with self.assertRaises(AccessError):
            loan.with_user(self.auditor).write({'remarks': 'x'})

    def test_asset_loan_delivery_recovery_and_write_off(self):
        loan = self._loan(self.bike_line, self.bike_product_line)
        loan.sudo().warehouse_location_id = self.warehouse.lot_stock_id
        loan.action_proceed()
        self.assertEqual(loan.state, 'wfd')
        picking = loan.sudo().picking_ids.with_user(self.storekeeper)
        # the warehouse's own Microfinance Delivery operation type, from the chosen location
        self.assertEqual(picking.sudo().picking_type_id.program_type, 'microfinance_delivery')
        self.assertEqual(picking.sudo().picking_type_id.warehouse_id, self.warehouse)
        self.assertEqual(picking.sudo().location_id, self.warehouse.lot_stock_id)
        picking.move_ids.write({'quantity': 1, 'picked': True})
        picking.with_context(skip_sms=True).button_validate()
        self.assertEqual(loan.state, 'done')
        self.assertEqual(len(loan.microfinance_line_ids), 10)

        self._set_overdue(loan.microfinance_line_ids[-1], 61)
        loan.action_send_to_recovery()
        with self.assertRaises(UserError):
            loan.action_send_to_recovery()
        action = loan.with_user(self.recovery).action_temp_recovered()
        self.env['return.microfinance.product'].with_user(self.recovery).with_context(action['context']).create({
            'product_id': self.bike.id, 'destination_location_id': self.warehouse.lot_stock_id.id,
        }).action_recovery_done()
        receipt = loan.sudo().picking_ids.filtered(lambda p: p.picking_type_code == 'incoming')
        receipt.move_ids.write({'quantity': 1, 'picked': True})
        receipt.with_user(self.storekeeper).with_context(skip_sms=True).button_validate()
        self.assertEqual(loan.state, 'recover')

        loan.with_user(self.recovery).action_fully_recovered()
        loan.sudo().remarks = 'cannot pay'
        loan.with_user(self.recovery).request_write_off()
        with self.assertRaises(AccessError):
            loan.with_user(self.write_off_2).action_right_of_granted()
        loan.with_user(self.write_off_1).action_right_of_granted()
        loan.with_user(self.write_off_2).action_right_of_granted()
        self.assertEqual(loan.state, 'right_granted')

    def test_pdc_upload_only_own_installments(self):
        import base64
        import io
        import openpyxl
        loan = self._loan(self.cash_line, self.cash_product_line)
        loan.action_move_to_treasury()
        loan.sudo()._complete_application()
        line = loan.microfinance_line_ids[0]
        workbook = openpyxl.Workbook()
        workbook.active.append(['Installment ID', 'Cheque Number', 'Bank Name', 'Amount', 'Cheque Date'])
        workbook.active.append([line.id, 'CHQ-1', 'HBL', line.amount, fields.Date.today()])
        buffer = io.BytesIO()
        workbook.save(buffer)
        loan.write({'pdc_attachment': base64.b64encode(buffer.getvalue()), 'pdc_attachment_name': 'pdc.xlsx'})
        loan.action_upload_cheques()
        self.assertEqual((line.cheque_no, line.bank_name, line.cheque_date), ('CHQ-1', 'HBL', fields.Date.today()))

        workbook.active.append([line.id + 100000, 'CHQ-2', 'X', 1, fields.Date.today()])
        buffer = io.BytesIO()
        workbook.save(buffer)
        loan.write({'pdc_attachment': base64.b64encode(buffer.getvalue())})
        with self.assertRaises(ValidationError):
            loan.action_upload_cheques()

    def test_pos_cheque_updates_pdc_and_recovery_copies_status(self):
        loan = self._loan(self.cash_line, self.cash_product_line)
        loan.action_move_to_treasury()
        loan.sudo()._complete_application()
        line = loan.microfinance_line_ids[0]
        pdc = self.env['microfinance.pdc.line'].create({
            'microfinance_id': loan.id, 'microfinance_line_id': line.id, 'cheque_no': 'CHQ-T1'})
        bank = self.env['account.journal'].search([('type', '=', 'bank')], limit=1)
        cheque = self.env['pos.cheque'].create({'name': 'CHQ-T1', 'bank_id': bank.id})
        cheque.action_clear()
        self.assertEqual((pdc.state_cheque, line.state, line.paid_amount), ('cleared', 'paid', line.amount))
        line2 = loan.microfinance_line_ids[1]
        pdc2 = self.env['microfinance.pdc.line'].create({
            'microfinance_id': loan.id, 'microfinance_line_id': line2.id, 'cheque_no': 'CHQ-T2'})
        self.env['pos.cheque'].create({'name': 'CHQ-T2', 'bank_id': bank.id}).action_bounce()
        self.assertEqual((pdc2.state_cheque, line2.state, line2.paid_amount), ('bounced', 'unpaid', 0))

        line.write({'paid_amount': line.amount, 'state': 'paid'})
        self._set_overdue(loan.microfinance_line_ids[-1], 61)
        loan.action_send_to_recovery()
        self.assertEqual(loan.state, 'in_recovery')
        self.assertEqual(loan.microfinance_recovery_line_ids[0].state, 'paid')
        self.assertEqual(loan.microfinance_recovery_line_ids[1].state, 'unpaid')

    def test_loan_amount_must_be_positive(self):
        # The product's price is the loan: a product without a price (or one
        # below the security deposit) would give a negative loan and installments
        self.cash_product.lst_price = 0
        loan = self.env['microfinance'].with_user(self.user).create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': self.scheme.id,
            'microfinance_scheme_line_id': self.cash_line.id, 'product_id': self.cash_product.id})
        loan.no_of_installment_id = self.cash_product_line.installment_ids
        self.assertLess(loan.total_amount, 0)
        with self.assertRaises(ValidationError):
            loan.action_move_to_hod()
        self.assertEqual(loan.state, 'draft')

    def test_paid_deposit_linked_to_loan(self):
        # The SD slip paid at the POS is set on the loan, ready for Move to Treasury
        loan = self.env['microfinance'].with_user(self.user).create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': self.scheme.id,
            'microfinance_scheme_line_id': self.cash_line.id, 'product_id': self.cash_product.id})
        loan.no_of_installment_id = self.cash_product_line.installment_ids
        loan.action_move_to_hod()
        loan.with_user(self.hod).action_move_to_member()
        loan.with_user(self.member).action_approve()
        loan.action_sd_slip()
        result = self.env['microfinance.installment'].with_user(self.cashier).create_microfinance_security_deposit(
            {'microfinance_request_no': loan.name, 'amount': loan.security_deposit})
        self.assertEqual(result['status'], 'success')
        self.assertEqual(loan.sd_slip_id.id, result['deposit_id'])
        self.assertEqual(loan.sd_slip_id.state, 'paid')
        loan._mf_security_deposit_paid()

    # ------------------------------------------------------------------
    # Several products on one application (2 solar plates + a battery)
    # ------------------------------------------------------------------
    def _solar_setup(self):
        Product = self.env['product.product']
        plate = Product.create({'name': 'Solar Plate T', 'type': 'product', 'list_price': 30000, 'is_microfinance': True})
        battery = Product.create({'name': 'Battery T', 'type': 'product', 'list_price': 40000, 'is_microfinance': True})
        for product, qty in ((plate, 4), (battery, 1)):
            self.env['stock.quant']._update_available_quantity(product, self.warehouse.lot_stock_id, qty)
        line = self.env['microfinance.scheme.line'].create({
            'microfinance_scheme_id': self.scheme.id, 'name': 'Solar', 'asset_type': 'movable_asset'})
        Setup = self.env['loan.product.line']
        Setup.create({'microfinance_scheme_line_id': line.id, 'product_id': plate.id, 'sd_amount': 3000,
                      'inst_amount': 2700, 'installment_ids': [(0, 0, {'no_of_installment': 10}),
                                                               (0, 0, {'no_of_installment': 12})]})
        Setup.create({'microfinance_scheme_line_id': line.id, 'product_id': battery.id, 'sd_amount': 4000,
                      'inst_amount': 3000, 'installment_ids': [(0, 0, {'no_of_installment': 12})]})
        return line, plate, battery

    def _solar_loan(self, line, plate, battery):
        self.scheme.multi_product = True
        return self.env['microfinance'].with_user(self.user).create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': self.scheme.id,
            'microfinance_scheme_line_id': line.id,
            'product_line_ids': [(0, 0, {'product_id': plate.id, 'quantity': 2}),
                                 (0, 0, {'product_id': battery.id, 'quantity': 1})]})

    def test_several_products_add_up(self):
        line, plate, battery = self._solar_setup()
        loan = self._solar_loan(line, plate, battery)
        plates = loan.product_line_ids.filtered(lambda l: l.product_id == plate)
        self.assertEqual((plates.subtotal, plates.sd_amount, plates.inst_amount), (60000, 6000, 5400))
        self.assertEqual(loan.product_amount, 100000)
        self.assertEqual(loan.security_deposit, 10000, '2 x 3000 + 4000')
        self.assertEqual(loan.amount, 8400, '2 x 2700 + 3000: the scheme setup x quantity')
        self.assertEqual(loan.product_id, plate, 'the first product line')
        # every installment count any product offers (plates 10 and 12, battery 12), once each
        self.assertEqual(loan.installment_domain.mapped('no_of_installment'), [10, 12])
        loan.no_of_installment_id = loan.installment_domain.filtered(lambda i: i.no_of_installment == 12)
        self.assertAlmostEqual(loan.installment_amount, loan.total_amount / 12, 2)
        with self.assertRaises(ValidationError):   # one line per product
            loan.write({'product_line_ids': [(0, 0, {'product_id': plate.id, 'quantity': 1})]})
        with self.assertRaises(Exception), mute_logger('odoo.sql_db'):   # quantity must be positive
            with self.env.cr.savepoint():
                loan.product_line_ids[0].quantity = 0

    def test_products_are_given_on_the_application_no_combos(self):
        """Products are given line by line on the application; combos are gone."""
        self.assertNotIn('microfinance.combo', self.env)
        self.assertNotIn('microfinance.combo.line', self.env)
        self.assertNotIn('combo_id', self.env['microfinance']._fields)
        self.assertNotIn('combo_id', self.env['microfinance.product.line']._fields)
        self.assertNotIn('combo_ids', self.env['microfinance.scheme.line']._fields)
        line, plate, battery = self._solar_setup()
        loan = self.env['microfinance'].with_user(self.user).create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': self.scheme.id,
            'microfinance_scheme_line_id': line.id})
        with self.assertRaisesRegex(ValidationError, 'please add the products given'):
            loan.action_move_to_hod()

    def test_products_editable_by_officer_then_hod_only(self):
        line, plate, battery = self._solar_setup()
        loan = self._solar_loan(line, plate, battery)
        loan.no_of_installment_id = line.loan_product_line_ids[1].installment_ids
        loan.action_move_to_hod()
        plates = loan.product_line_ids.filtered(lambda l: l.product_id == plate)
        with self.assertRaises(UserError):
            plates.with_user(self.user).quantity = 3
        plates.with_user(self.hod).quantity = 3          # the HOD can vary it during approval
        self.assertEqual(loan.product_amount, 130000)
        self.assertTrue(any('Product line changed' in (m.body or '') for m in loan.message_ids))
        loan.with_user(self.hod).action_move_to_member()
        with self.assertRaises(UserError):
            plates.with_user(self.hod).quantity = 1
        with self.assertRaises(UserError):
            loan.product_line_ids.with_user(self.hod).unlink()

    def test_several_products_delivered_and_taken_back(self):
        line, plate, battery = self._solar_setup()
        loan = self._solar_loan(line, plate, battery)
        loan.no_of_installment_id = line.loan_product_line_ids[1].installment_ids
        loan.action_move_to_hod()
        loan.with_user(self.hod).action_move_to_member()
        loan.with_user(self.member).action_approve()
        loan.action_sd_slip()
        result = self.env['microfinance.installment'].with_user(self.cashier).create_microfinance_security_deposit(
            {'microfinance_request_no': loan.name, 'amount': loan.security_deposit})
        self.assertEqual(result['status'], 'success')
        loan.write({'sd_slip_id': result['deposit_id'], 'delivery_date': fields.Date.today()})
        loan.sudo().warehouse_location_id = self.warehouse.lot_stock_id
        self.assertTrue(all(l.on_hand_qty >= l.quantity for l in loan.product_line_ids))
        loan.action_proceed()
        picking = loan.sudo().picking_ids
        self.assertEqual(sorted(picking.move_ids.mapped(lambda m: (m.product_id.name, m.product_uom_qty))),
                         [('Battery T', 1.0), ('Solar Plate T', 2.0)])
        for move in picking.move_ids:
            move.write({'quantity': move.product_uom_qty, 'picked': True})
        picking.with_user(self.storekeeper).with_context(skip_sms=True).button_validate()
        self.assertEqual(loan.state, 'done')
        self.assertEqual(len(loan.microfinance_line_ids), 12)
        self.assertAlmostEqual(sum(loan.microfinance_line_ids.mapped('amount')), loan.total_amount)

        self._set_overdue(loan.microfinance_line_ids[-1], 61)
        loan.action_send_to_recovery()
        action = loan.with_user(self.recovery).action_temp_recovered()
        self.assertEqual(set(action['context']['default_product_domain']), {plate.id, battery.id})
        self.env['return.microfinance.product'].with_user(self.recovery).with_context(action['context']).create({
            'destination_location_id': self.warehouse.lot_stock_id.id,
        }).action_recovery_done()
        receipt = loan.sudo().picking_ids.filtered(lambda p: p.picking_type_code == 'incoming')
        self.assertEqual(sorted(receipt.move_ids.mapped(lambda m: (m.product_id.name, m.product_uom_qty))),
                         [('Battery T', 1.0), ('Solar Plate T', 2.0)], 'every product comes back')

    def test_cancelled_delivery_proceeded_again_and_source_changed(self):
        """A cancelled Microfinance delivery puts the loan back to Approved
        (Proceed makes a new one); the storekeeper may change its source."""
        line, plate, battery = self._solar_setup()
        loan = self._solar_loan(line, plate, battery)
        loan.no_of_installment_id = line.loan_product_line_ids[1].installment_ids
        loan.action_move_to_hod()
        loan.with_user(self.hod).action_move_to_member()
        loan.with_user(self.member).action_approve()
        loan.action_sd_slip()
        result = self.env['microfinance.installment'].with_user(self.cashier).create_microfinance_security_deposit(
            {'microfinance_request_no': loan.name, 'amount': loan.security_deposit})
        loan.write({'sd_slip_id': result['deposit_id'], 'delivery_date': fields.Date.today()})
        loan.sudo().warehouse_location_id = self.warehouse.lot_stock_id
        loan.action_proceed()
        self.assertEqual(loan.state, 'wfd')
        loan.sudo().picking_ids.action_cancel()
        self.assertEqual(loan.state, 'approve', 'back to Approved')
        loan.action_proceed()
        delivery = loan.sudo().picking_ids.filtered(lambda p: p.state != 'cancel')
        self.assertEqual(len(delivery), 1)
        shelf = self.env['stock.location'].create({'name': 'MF Shelf', 'location_id': self.warehouse.lot_stock_id.id})
        for product in (plate, battery):
            self.env['stock.quant']._update_available_quantity(product, shelf, 10)
        delivery.location_id = shelf
        self.assertEqual(delivery.move_line_ids.location_id, shelf, 'the reservation follows the source')

    def test_delivery_without_sale_order_standard_valuation(self):
        """No sale order: the delivery is made straight from stock to Customers,
        with Odoo's standard valuation (Dr Stock Output / Cr Stock); the recovery
        comes back from Customers, linked to the delivery, and reverses it."""
        line, plate, battery = self._solar_setup()
        Account = self.env['account.account']
        valuation = Account.create({'code': 'MF1001', 'name': 'MF Stock', 'account_type': 'asset_current'})
        stock_in = Account.create({'code': 'MF2001', 'name': 'MF Stock Input', 'account_type': 'liability_current'})
        stock_out = Account.create({'code': 'MF1002', 'name': 'MF Stock Output', 'account_type': 'asset_current'})
        journal = self.env['account.journal'].create({'name': 'MF Stock Journal', 'code': 'MFSJ', 'type': 'general'})
        category = self.env['product.category'].create({
            'name': 'MF Automated', 'property_cost_method': 'standard', 'property_valuation': 'real_time',
            'property_stock_valuation_account_id': valuation.id,
            'property_stock_account_input_categ_id': stock_in.id,
            'property_stock_account_output_categ_id': stock_out.id,
            'property_stock_journal': journal.id})
        (plate | battery).write({'categ_id': category.id})
        plate.standard_price, battery.standard_price = 25000, 35000
        customers = self.env.ref('stock.stock_location_customers')

        loan = self._solar_loan(line, plate, battery)
        loan.no_of_installment_id = line.loan_product_line_ids[1].installment_ids
        loan.action_move_to_hod()
        loan.with_user(self.hod).action_move_to_member()
        loan.with_user(self.member).action_approve()
        loan.action_sd_slip()
        result = self.env['microfinance.installment'].with_user(self.cashier).create_microfinance_security_deposit(
            {'microfinance_request_no': loan.name, 'amount': loan.security_deposit})
        loan.write({'sd_slip_id': result['deposit_id'], 'delivery_date': fields.Date.today()})
        loan.sudo().warehouse_location_id = self.warehouse.lot_stock_id
        sale_orders = self.env['sale.order'].sudo().search_count([])
        loan.action_proceed()
        self.assertFalse(loan.sudo().sale_order_id)
        self.assertEqual(self.env['sale.order'].sudo().search_count([]), sale_orders, 'no sale order made')
        delivery = loan.sudo().picking_ids
        self.assertEqual(delivery.picking_type_id.program_type, 'microfinance_delivery')
        self.assertEqual((delivery.location_id, delivery.location_dest_id, delivery.partner_id),
                         (self.warehouse.lot_stock_id, customers, self.donee))
        self.assertEqual(delivery.state, 'assigned')
        for move in delivery.move_ids:
            move.write({'quantity': move.product_uom_qty, 'picked': True})
        delivery.with_user(self.storekeeper).with_context(skip_sms=True).button_validate()
        self.assertEqual(loan.state, 'done')

        def balances(picking):
            lines = picking.move_ids.account_move_ids.line_ids
            return {account: sum(lines.filtered(lambda l: l.account_id == account).mapped('balance'))
                    for account in lines.account_id}
        self.assertEqual(balances(delivery), {stock_out: 85000.0, valuation: -85000.0},
                         'standard: Dr Stock Output / Cr Stock, 2 x 25000 + 35000 at cost')

        self._set_overdue(loan.microfinance_line_ids[-1], 61)
        loan.action_send_to_recovery()
        action = loan.with_user(self.recovery).action_temp_recovered()
        self.env['return.microfinance.product'].with_user(self.recovery).with_context(action['context']).create({
            'destination_location_id': self.warehouse.lot_stock_id.id,
        }).action_recovery_done()
        receipt = loan.sudo().picking_ids.filtered(lambda p: p.picking_type_code == 'incoming')
        self.assertEqual(receipt.location_id, customers)
        self.assertEqual(receipt.move_ids.origin_returned_move_id, delivery.move_ids)
        for move in receipt.move_ids:
            move.write({'quantity': move.product_uom_qty, 'picked': True})
        receipt.sudo()._action_done()
        self.assertEqual(balances(receipt), {valuation: 85000.0, stock_out: -85000.0},
                         'standard return: the delivery reversed')

    def test_migration_old_sale_orders_nothing_to_invoice(self):
        import importlib.util
        from odoo.modules.module import get_module_path
        line, plate, battery = self._solar_setup()
        loan = self._solar_loan(line, plate, battery)
        plate.invoice_policy = 'order'
        order = self.env['sale.order'].sudo().create({
            'partner_id': self.donee.id,
            'order_line': [(0, 0, {'product_id': plate.id, 'product_uom_qty': 2, 'price_unit': 30000})]})
        order.write({'state': 'sale'})
        other = order.copy()
        other.write({'state': 'sale'})
        loan.sudo().sale_order_id = order
        self.env.flush_all()
        self.assertEqual(order.invoice_status, 'to invoice')
        path = get_module_path('bn_microfinance') + '/migrations/17.0.1.7.0/post-migrate.py'
        spec = importlib.util.spec_from_file_location('mf_post_migrate_1_7', path)
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        script.migrate(self.env.cr, '17.0.1.6.16')
        self.env.invalidate_all()
        self.assertEqual((order.invoice_status, order.locked), ('no', True))
        self.assertEqual(order.order_line.invoice_status, 'no')
        self.assertEqual(other.invoice_status, 'to invoice', 'a sale order of no loan is untouched')

    def test_not_enough_stock_of_one_product(self):
        line, plate, battery = self._solar_setup()
        loan = self._solar_loan(line, plate, battery)
        loan.product_line_ids.filtered(lambda l: l.product_id == battery).quantity = 2   # only 1 in stock
        loan.sudo().warehouse_location_id = self.warehouse.lot_stock_id
        self.assertFalse(loan.product_line_ids.filtered(lambda l: l.product_id == battery).on_hand_qty >= 2)
        loan.sudo().write({'state': 'approve', 'delivery_date': fields.Date.today()})
        self.env.company.stop_negative_stock = True
        with self.assertRaisesRegex(ValidationError, 'Battery T'):
            loan.sudo()._create_microfinance_delivery()
        # Stop Negative Stock off: delivered all the same (the stock may go below zero)
        self.env.company.stop_negative_stock = False
        loan.sudo()._create_microfinance_delivery()
        delivery = loan.sudo().picking_ids
        self.assertEqual(delivery.picking_type_id.program_type, 'microfinance_delivery')
        self.assertFalse(loan.sudo().sale_order_id, 'no sale order: nothing is sold')

    def test_form_locked_after_its_step(self):
        """One state rule on every program form: the application is filled in
        Draft; later only each step's own fields can be changed."""
        from lxml import etree
        arch = etree.fromstring(self.env['microfinance'].get_view(view_type='form')['arch'])

        def readonly(name):
            return arch.xpath("//sheet//field[@name='%s']" % name)[0].get('readonly')
        self.assertEqual(readonly('company_name'), "state not in ['draft']")
        self.assertEqual(readonly('monthly_income'), "state not in ['draft']")
        self.assertEqual(readonly('hod_remarks'), "state != 'hod_approve'", "the HOD writes remarks in HOD Approval")
        self.assertEqual(readonly('product_line_ids'), "state not in ('draft', 'hod_approve')")
        # the quantity follows the scheme ("Multiple Products & Quantity"), else the line rules
        self.assertEqual(arch.xpath("//field[@name='product_line_ids']//field[@name='quantity']")[0].get('readonly'),
                         'not parent.multi_product')
        # the products are on their own page, the first of the notebook (open by default)
        pages = arch.xpath("//sheet/notebook/page")
        self.assertEqual(pages[0].get('name'), 'products')
        self.assertFalse(pages[0].get('invisible'), 'the Products page shows in every state')
        self.assertTrue(arch.xpath("//page[@name='products']/field[@name='product_line_ids']"))
        self.assertFalse(arch.xpath("//sheet/field[@name='product_line_ids'] | //sheet/separator[@string='Products']"),
                         'no product list left on the sheet itself')
        for model in ('welfare', 'sadqa.jariya', 'medical.equipment', 'donation.home.service'):
            if model in self.env:
                self.assertTrue(self.env[model]._bn_edit_states, model)

    # ------------------------------------------------------------------
    # Server action: fill product lines left without amounts
    # ------------------------------------------------------------------
    def _empty_lines(self, loan):
        """As the upgrade left them: approved, with the lines' amounts at 0."""
        loan.product_line_ids.sudo().with_context(mf_migration=True).write(
            {'price_unit': 0, 'subtotal': 0, 'sd_amount': 0, 'inst_amount': 0, 'loan_product_line_id': False})
        self.assertEqual((loan.product_amount, loan.security_deposit, loan.amount), (0, 0, 0))

    def _mf_admin(self):
        return _with_stock_scope(self.env['res.users'].create({
            'name': 'mf_t_admin', 'login': 'mf_t_admin', 'groups_id': [(6, 0, [
                self.env.ref('base.group_user').id, self.env.ref('bn_microfinance.microfinance_admin_group').id])]}))

    def test_fill_product_line_amounts(self):
        line, plate, battery = self._solar_setup()
        loan = self._solar_loan(line, plate, battery)
        loan.no_of_installment_id = line.loan_product_line_ids[1].installment_ids
        loan.action_move_to_hod()
        loan.with_user(self.hod).action_move_to_member()
        loan.with_user(self.member).action_approve()
        installment, period = loan.installment_amount, loan.installment_period
        self._empty_lines(loan)
        admin = self._mf_admin()
        with self.assertRaises(AccessError):
            loan.with_user(self.user).action_fill_product_line_amounts()
        result = loan.with_user(admin).action_fill_product_line_amounts()
        self.assertEqual(result['params']['type'], 'success')
        plates = loan.product_line_ids.filtered(lambda l: l.product_id == plate)
        self.assertEqual((plates.price_unit, plates.subtotal, plates.sd_amount, plates.inst_amount),
                         (30000, 60000, 6000, 5400))
        self.assertEqual(plates.loan_product_line_id.product_id, plate)
        self.assertEqual((loan.product_amount, loan.security_deposit, loan.amount), (100000, 10000, 8400))
        self.assertEqual(loan.total_amount, 90000)
        self.assertEqual((loan.installment_amount, loan.installment_period), (installment, period),
                         'the approved plan is kept')
        self.assertIn('Product line amounts filled', ' '.join(loan.message_ids.mapped('body')))

        # a line with amounts is not changed; running again changes nothing
        plates.sudo().with_context(mf_migration=True).write({'sd_amount': 1234})
        result = loan.with_user(admin).action_fill_product_line_amounts()
        self.assertEqual(plates.sd_amount, 1234)
        self.assertEqual(result['params']['type'], 'warning', 'nothing to fill')

    def test_fill_product_line_amounts_without_scheme_setup(self):
        line, plate, battery = self._solar_setup()
        loan = self._solar_loan(line, plate, battery)
        self._empty_lines(loan)   # unlinks the lines from their setup, so it can be removed
        line.loan_product_line_ids.filtered(lambda s: s.product_id == battery).unlink()
        self._empty_lines(loan)
        result = loan.with_user(self._mf_admin()).action_fill_product_line_amounts()
        self.assertEqual(result['params']['type'], 'warning')
        batteries = loan.product_line_ids.filtered(lambda l: l.product_id == battery)
        self.assertEqual((batteries.price_unit, batteries.sd_amount, batteries.inst_amount), (40000, 0, 0))
        self.assertEqual(loan.product_line_ids.filtered(lambda l: l.product_id == plate).sd_amount, 6000)
        self.assertIn('No setup on the scheme for', ' '.join(loan.message_ids.mapped('body')))

    def test_fill_product_line_amounts_server_action(self):
        action = self.env.ref('bn_microfinance.action_fill_product_line_amounts')
        self.assertEqual(action.binding_model_id.model, 'microfinance')
        self.assertEqual(action.groups_id, self.env.ref('bn_microfinance.microfinance_admin_group'))

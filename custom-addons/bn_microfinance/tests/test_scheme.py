from datetime import timedelta

from lxml import etree

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from .test_microfinance import _with_stock_scope


@tagged('post_install', '-at_install')
class TestMicrofinanceScheme(TransactionCase):
    """The scheme set-up (Master Setup > Microfinance Scheme) and how loans follow it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        ref = env.ref
        expense = env['account.account'].search([('account_type', '=', 'expense'), ('company_id', '=', env.company.id)], limit=1)
        cls.product = env['product.product'].create({'name': 'Scheme Cash T', 'type': 'service', 'list_price': 60000,
                                                     'is_microfinance': True, 'property_account_expense_id': expense.id})
        cls.other = env['product.product'].create({'name': 'Scheme Other T', 'type': 'service', 'list_price': 10000,
                                                   'is_microfinance': True})
        cls.scheme = env['microfinance.scheme'].create({'name': 'Scheme S', 'prefix': 'SS/', 'installment_type': 'monthly'})
        cls.line = env['microfinance.scheme.line'].create({'microfinance_scheme_id': cls.scheme.id, 'name': 'Cash S',
                                                           'asset_type': 'cash'})
        cls.setup = env['loan.product.line'].create({
            'microfinance_scheme_line_id': cls.line.id, 'product_id': cls.product.id, 'sd_amount': 6000,
            'inst_amount': 4500, 'installment_ids': [(0, 0, {'no_of_installment': 12})]})
        tags = [ref('bn_profile_management.donee_partner_category').id,
                ref('bn_profile_management.individual_partner_category').id,
                ref('bn_profile_management.microfinance_partner_category').id]
        cls.donee = env['res.partner'].create({'name': 'Scheme Donee T', 'mobile': '3029876111',
                                               'date_of_birth': '1990-01-01', 'category_id': [(6, 0, tags)]})

        def user(login, *groups):
            return _with_stock_scope(env['res.users'].create({'name': login, 'login': login, 'groups_id': [
                (6, 0, [ref('base.group_user').id] + [ref(g).id for g in groups])]}))
        group = 'bn_microfinance.microfinance_%s_group'
        cls.user = user('mfs_t_user', group % 'user')
        cls.hod = user('mfs_t_hod', group % 'hod')
        cls.member = user('mfs_t_member', group % 'member')
        cls.manager = user('mfs_t_manager', group % 'manager')

    def _loan(self, line=None, product=None):
        loan = self.env['microfinance'].with_user(self.user).create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': self.scheme.id,
            'microfinance_scheme_line_id': (line or self.line).id, 'product_id': (product or self.product).id})
        loan.no_of_installment_id = loan.installment_domain[:1]
        return loan

    def _approved(self):
        loan = self._loan()
        loan.action_move_to_hod()
        loan.with_user(self.hod).action_move_to_member()
        loan.with_user(self.member).action_approve()
        return loan

    # --- the scheme form ("Missing token") -------------------------------------
    def test_scheme_form_has_no_combos_and_no_typos(self):
        """The scheme line dialog shows its products only (combos are gone), and
        every field option is spelled `options` ("Missing token")."""
        arch = etree.fromstring(self.env['microfinance.scheme'].get_views([(False, 'form')])['views']['form']['arch'])
        self.assertFalse(arch.xpath("//field[@name='combo_ids']"))
        self.assertTrue(arch.xpath("//field[@name='microfinance_scheme_line_ids']//field[@name='loan_product_line_ids']"))
        self.assertFalse(arch.xpath("//field[@option]"), 'options, not option')
        app = etree.fromstring(self.env['microfinance'].get_views([(False, 'form')])['views']['form']['arch'])
        self.assertFalse(app.xpath("//field[@name='combo_id']"))
        self.assertTrue(app.xpath("//field[@name='product_line_ids']//field[@name='advance_donation_amount']"))

    # --- Recovery Config ---------------------------------------------------------
    def test_recovery_days_from_the_scheme(self):
        loan = self._approved()
        loan.sudo().write({'state': 'done', 'delivery_date': fields.Date.today()})
        loan.sudo().compute_installment()
        first = loan.microfinance_line_ids[:1]
        first.sudo().due_date = fields.Date.today() - timedelta(days=20)
        self.assertFalse(loan.can_send_to_recovery, '0 in Recovery Config: 60 days')
        self.scheme.monthly_recovery_days = 15
        loan.invalidate_recordset(['can_send_to_recovery'])
        self.assertTrue(loan.can_send_to_recovery, '20 days unpaid, the scheme allows 15 (monthly)')
        self.scheme.write({'monthly_recovery_days': 0, 'daily_recovery_days': 15})
        loan.invalidate_recordset(['can_send_to_recovery'])
        self.assertFalse(loan.can_send_to_recovery, 'daily days do not apply to a monthly loan')
        with self.assertRaises(Exception), mute_logger('odoo.sql_db'):
            with self.env.cr.savepoint():
                self.scheme.daily_recovery_days = -1
                self.scheme.flush_recordset()

    # --- the approved plan does not move -----------------------------------------
    def test_approved_loan_keeps_its_amounts(self):
        draft = self._loan()
        at_member = self._loan()
        at_member.action_move_to_hod()
        at_member.with_user(self.hod).action_move_to_member()
        loan = self._approved()
        before = (loan.product_amount, loan.security_deposit, loan.total_amount, loan.installment_amount,
                  loan.installment_period)
        self.assertEqual(before, (60000, 6000, 54000, 4500, 12))
        self.setup.write({'sd_amount': 9000, 'inst_amount': 1000})
        self.product.lst_price = 90000
        self.env.flush_all()
        loan.invalidate_recordset()
        self.assertEqual((loan.product_amount, loan.security_deposit, loan.total_amount, loan.installment_amount,
                          loan.installment_period), before, 'approved: kept as approved')
        self.assertEqual((draft.product_amount, draft.security_deposit), (90000, 9000), 'draft: follows the scheme')
        # in Member Approval the advance donations can still change: the amounts still follow
        self.assertEqual((at_member.product_amount, at_member.security_deposit, at_member.total_amount,
                          at_member.installment_amount), (90000, 9000, 81000, 6750), 'member approval: follows')

    # --- an application needs an installment plan ------------------------------
    def test_no_installment_plan_refused(self):
        line = self.env['microfinance.scheme.line'].create({'microfinance_scheme_id': self.scheme.id, 'name': 'No plan'})
        self.env['loan.product.line'].create({'microfinance_scheme_line_id': line.id, 'product_id': self.product.id,
                                              'sd_amount': 1000})
        loan = self._loan(line)
        with self.assertRaisesRegex(ValidationError, 'no installment plan'):
            loan.action_move_to_hod()

    def test_products_without_common_installments_refused(self):
        line = self.env['microfinance.scheme.line'].create({'microfinance_scheme_id': self.scheme.id, 'name': 'Mixed'})
        Setup = self.env['loan.product.line']
        Setup.create({'microfinance_scheme_line_id': line.id, 'product_id': self.product.id,
                      'installment_ids': [(0, 0, {'no_of_installment': 6})]})
        Setup.create({'microfinance_scheme_line_id': line.id, 'product_id': self.other.id,
                      'installment_ids': [(0, 0, {'no_of_installment': 12})]})
        loan = self.env['microfinance'].with_user(self.user).create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': self.scheme.id, 'microfinance_scheme_line_id': line.id,
            'product_line_ids': [(0, 0, {'product_id': self.product.id}), (0, 0, {'product_id': self.other.id})]})
        with self.assertRaisesRegex(ValidationError, 'in common'):
            loan.action_move_to_hod()

    def test_scheme_line_of_another_scheme_refused(self):
        other_scheme = self.env['microfinance.scheme'].create({'name': 'Other S'})
        loan = self._loan()
        loan.sudo().microfinance_scheme_id = other_scheme
        with self.assertRaisesRegex(ValidationError, 'is not an application of scheme'):
            loan.action_move_to_hod()

    # --- set-up rules --------------------------------------------------------------
    @mute_logger('odoo.sql_db')
    def test_product_set_up_once_per_line(self):
        with self.assertRaises(Exception):  # IntegrityError (unique) or ValidationError
            with self.env.cr.savepoint():
                self.env['loan.product.line'].create({'microfinance_scheme_line_id': self.line.id,
                                                      'product_id': self.product.id})
                self.env.flush_all()

    def test_set_up_in_use_cannot_be_deleted(self):
        self._loan()
        Manager = self.env(user=self.manager)
        for record in (self.scheme, self.line, self.setup):
            with self.assertRaises(UserError):
                with self.env.cr.savepoint():
                    record.with_env(Manager).unlink()
        # an unused line (with its products and options) is deleted by the manager
        spare = self.env['microfinance.scheme.line'].create({
            'microfinance_scheme_id': self.scheme.id, 'name': 'Spare',
            'loan_product_line_ids': [(0, 0, {'product_id': self.other.id,
                                              'installment_ids': [(0, 0, {'no_of_installment': 3})]})]})
        spare.loan_product_line_ids.installment_ids.with_env(Manager).unlink()
        spare.loan_product_line_ids.with_env(Manager).unlink()
        spare.with_env(Manager).unlink()
        self.assertFalse(spare.exists())

    def test_several_schemes_renamed_keep_their_numbering(self):
        second = self.env['microfinance.scheme'].create({'name': 'Second S', 'prefix': 'S2/'})
        (self.scheme | second).write({'prefix': 'NEW/'})
        for scheme in (self.scheme, second):
            self.assertEqual(scheme._sequence().prefix, 'NEW/')
        self.assertTrue(self._loan().name.startswith('MF/NEW/'))

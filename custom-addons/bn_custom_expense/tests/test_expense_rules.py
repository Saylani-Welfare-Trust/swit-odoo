# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestExpenseRules(TransactionCase):
    """The expense rules hold on every save, not only on the form."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employee = cls.env['hr.employee'].create({'name': 'Expense Employee'})
        cls.product = cls.env['product.product'].create({'name': 'Expense Taxi', 'can_be_expensed': True,
                                                          'standard_price': 0})

    def _vals(self, **kw):
        vals = {'name': 'Taxi', 'employee_id': self.employee.id, 'product_id': self.product.id,
                'total_amount_currency': 500, 'date': fields.Date.today()}
        vals.update(kw)
        return vals

    def test_valid_expense(self):
        expense = self.env['hr.expense'].create(self._vals(payment_mode='own_account'))
        self.assertEqual(expense.payment_mode, 'own_account')

    def test_company_paid_refused(self):
        with self.assertRaises(ValidationError):
            self.env['hr.expense'].create(self._vals(payment_mode='company_account'))
        expense = self.env['hr.expense'].create(self._vals())
        with self.assertRaises(ValidationError):
            expense.write({'payment_mode': 'company_account'})

    def test_dates_refused(self):
        today = fields.Date.today()
        with self.assertRaises(ValidationError):
            self.env['hr.expense'].create(self._vals(date=today + timedelta(days=1)))
        with self.assertRaises(ValidationError):
            self.env['hr.expense'].create(self._vals(date=today - timedelta(days=91)))


@tagged('post_install', '-at_install')
class TestExpenseReportBranch(TransactionCase):
    """An expense report is seen by the users of its expenses' branch only."""

    def test_report_follows_its_expenses(self):
        env = self.env
        option = env['location.option'].search([('name', '=', 'Branch')], limit=1) \
            or env['location.option'].create({'name': 'Branch'})
        plan = env['account.analytic.plan'].create({'name': 'ER Locations'})
        Account = env['account.analytic.account']
        ours, theirs = (Account.create({'name': name, 'plan_id': plan.id, 'location_option_id': option.id})
                        for name in ('ER Gulshan', 'ER Lahore'))
        employee = env['hr.employee'].create({'name': 'ER Employee'})
        product = env['product.product'].create({'name': 'ER Taxi', 'can_be_expensed': True, 'standard_price': 0})
        sheets = {}
        for account in (ours, theirs):
            expense = env['hr.expense'].create({
                'name': 'Taxi', 'employee_id': employee.id, 'product_id': product.id, 'payment_mode': 'own_account',
                'total_amount_currency': 500, 'date': fields.Date.today(),
                'analytic_distribution': {str(account.id): 100}})
            self.assertEqual(expense.analytic_branch_id, account)
            sheets[account] = env['hr.expense.sheet'].create({
                'name': 'ER %s' % account.name, 'employee_id': employee.id, 'expense_line_ids': [(6, 0, expense.ids)]})
        user = env['res.users'].with_context(no_reset_password=True).create({
            'name': 'ER branch', 'login': 'er_branch', 'allowed_node_ids': [(6, 0, ours.ids)],
            'groups_id': [(6, 0, [env.ref('base.group_user').id, env.ref('hr_expense.group_hr_expense_manager').id])]})
        seen = env['hr.expense.sheet'].with_user(user).search([('id', 'in', [s.id for s in sheets.values()])])
        self.assertEqual(seen, sheets[ours])

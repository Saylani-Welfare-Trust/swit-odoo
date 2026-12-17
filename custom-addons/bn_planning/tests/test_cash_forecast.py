from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from odoo.addons.bn_stock_location.tests.test_node_access import NodeFixture


@tagged('post_install', '-at_install')
class TestCashForecast(NodeFixture):
    """The Cash Forecast reads the programs that are installed: each test needs
    its program and is skipped without it. Program states are set in SQL, as
    the report only reads them (no button side effects)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.env['planning.cash.forecast'])
        cls.donee = cls.env['res.partner'].create({'name': 'CF Donee'})
        category = cls.env.ref('bn_welfare.disbursement_category_Cash', raise_if_not_found=False)
        cls.cash = category
        cls.in_kind = cls.env.ref('bn_welfare.disbursement_category_in_kind', raise_if_not_found=False)
        cls.viewer = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'cf_branch', 'login': 'cf_branch', 'all_nodes': False,
            'allowed_node_ids': [(6, 0, cls.gulshan.ids)],
            'groups_id': [(6, 0, [cls.env.ref('base.group_user').id,
                                  cls.env.ref('bn_planning.group_planning_finance').id])]})

    def _need(self, *models):
        missing = [model for model in models if model not in self.env]
        if missing:
            self.skipTest('not installed: %s' % ', '.join(missing))

    def _set(self, record, **vals):
        """Write columns as the program would have left them."""
        self.env.flush_all()
        columns = ', '.join('%s = %%s' % column for column in vals)
        self.env.cr.execute('UPDATE %s SET %s WHERE id = %%s' % (record._table, columns),
                            [*vals.values(), record.id])
        record.invalidate_recordset()

    def _rows(self, record, user=None):
        Forecast = self.env['planning.cash.forecast'].with_user(user or self.env.user)
        self.env.flush_all()
        Forecast.invalidate_model()
        return Forecast.search([('res_model', '=', record._name), ('res_id', '=', record.id)])

    def d(self, days):
        return self.today + timedelta(days=days)

    # ── Welfare / Sadqa e Jariya ──────────────────────────────────────────
    def _welfare(self, state='approve', order_type='one_time'):
        app = self.env['welfare'].create({'donee_id': self.donee.id})
        self._set(app, state=state, order_type=order_type, node_id=self.gulshan.id)
        return app

    def _welfare_line(self, app, state='draft', category=None, days=5, amount=1000, model='welfare.line'):
        line = self.env[model].create({'welfare_id': app.id})
        amount_column = 'total_amount' if model == 'welfare.line' else 'amount'
        self._set(line, state=state, disbursement_category_id=(category or self.cash).id,
                  collection_date=self.d(days), node_id=self.gulshan.id, **{amount_column: amount})
        return line

    def test_welfare_cash_to_disburse(self):
        self._need('welfare', 'welfare.line')
        app = self._welfare()
        self._welfare_line(app, amount=1000)
        self._welfare_line(app, amount=300, state='delivered')  # voucher made, still unpaid
        self._welfare_line(app, amount=400, state='pending')  # officer already collected the cash
        self._welfare_line(app, amount=500, state='disbursed')  # paid already
        self._welfare_line(app, amount=700, category=self.in_kind)  # goods, not cash
        rows = self._rows(app)
        self.assertEqual(sorted(rows.mapped('amount_out')), [300, 1000])
        row = rows[0]
        self.assertEqual((row.program, row.kind, row.direction), ('welfare', 'disbursement', 'out'))
        self.assertEqual((row.node_id, row.partner_id, row.date), (self.gulshan, self.donee, self.d(5)))
        self.assertEqual(row.amount_net, -row.amount_out)
        # not approved (yet), or rejected: nothing promised
        for state in ('hod_approve', 'reject'):
            self._set(app, state=state)
            self.assertFalse(self._rows(app), state)

    def test_welfare_recurring_months(self):
        self._need('welfare', 'welfare.recurring.line')
        app = self._welfare(state='recurring', order_type='recurring')
        # the one-time lines of a recurring application are not its payments
        if 'welfare.line' in self.env:
            self._welfare_line(app, amount=999)
        for month, state in ((0, 'draft'), (30, 'draft'), (-30, 'disbursed')):
            self._welfare_line(app, state=state, days=month, amount=2000, model='welfare.recurring.line')
        rows = self._rows(app)
        self.assertEqual(rows.mapped('amount_out'), [2000, 2000])
        self.assertTrue(all(' · ' in name for name in rows.mapped('name')), 'the month is named')

    def test_sadqa_jariya(self):
        self._need('sadqa.jariya', 'sadqa.jariya.line')
        app = self.env['sadqa.jariya'].create({})
        self._set(app, state='approve', order_type='one_time', node_id=self.johar.id, donee_id=self.donee.id)
        line = self.env['sadqa.jariya.line'].create({'application_id': app.id})
        self._set(line, state='draft', disbursement_category_id=self.cash.id, collection_date=self.d(3),
                  total_amount=4500, node_id=self.johar.id)
        row = self._rows(app)
        self.assertEqual((row.program, row.amount_out, row.node_id), ('sadqa_jariya', 4500, self.johar))

    # ── Microfinance ──────────────────────────────────────────────────────
    def _loan(self, state='approve', asset_type='cash'):
        loan = self.env['microfinance'].create({'donee_id': self.donee.id})
        self._set(loan, state=state, asset_type=asset_type, product_amount=50000, delivery_date=self.d(10),
                  node_id=self.gulshan.id)
        return loan

    def test_microfinance_cash_loan_to_give(self):
        self._need('microfinance')
        loan = self._loan()
        row = self._rows(loan).filtered(lambda r: r.kind == 'loan')
        self.assertEqual((row.direction, row.amount_out, row.date), ('out', 50000, self.d(10)))
        self._set(loan, state='done')  # given
        self.assertFalse(self._rows(loan).filtered(lambda r: r.kind == 'loan'))
        asset = self._loan(asset_type='movable_asset')  # goods, not cash
        self.assertFalse(self._rows(asset))

    def test_microfinance_instalments_to_receive(self):
        self._need('microfinance', 'microfinance.line')
        loan = self._loan(state='done')
        Line = self.env['microfinance.line']

        def due(days, amount, state='unpaid', paid=0, kind='installment'):
            line = Line.create({'microfinance_id': loan.id})
            self._set(line, due_date=self.d(days), amount=amount, paid_amount=paid, state=state,
                      payment_type=kind)
            return line

        due(30, 5000)
        due(60, 5000, state='partial', paid=2000)
        due(-10, 5000, state='overdue')
        due(-40, 5000, state='paid', paid=5000)
        due(0, 8000, kind='security')
        rows = self._rows(loan)
        self.assertEqual(sorted(rows.mapped('amount_in')), [3000, 5000, 5000, 8000])
        self.assertEqual(rows.filtered(lambda r: r.amount_in == 8000).kind, 'security_deposit')
        late = rows.filtered('overdue')
        self.assertEqual((late.due_date, late.date), (self.d(-10), self.today), 'overdue: shown under today')
        # closed or written off: nothing more expected
        self._set(loan, state='close')
        self.assertFalse(self._rows(loan))

    # ── Medical Equipment ─────────────────────────────────────────────────
    def test_medical_security_deposit_awaited(self):
        self._need('medical.equipment', 'medical.equipment.line')
        # created in SQL: the request's own checks need a full set-up the report does not read
        cr = self.env.cr
        cr.execute("INSERT INTO medical_equipment (name, state, node_id, donee_id) VALUES ('CF ME', 'approved', %s, %s) "
                   "RETURNING id", (self.gulshan.id, self.donee.id))
        request = self.env['medical.equipment'].browse(cr.fetchone()[0])
        for deposit in (1500, 2500):
            cr.execute("INSERT INTO medical_equipment_line (medical_equipment_id, security_deposit) VALUES (%s, %s)",
                       (request.id, deposit))
        row = self._rows(request)
        self.assertEqual((row.direction, row.kind, row.amount_in, row.date),
                         ('in', 'security_deposit', 4000, self.today))
        self._set(request, state='sd_received')
        self.assertFalse(self._rows(request))

    # ── access, view ──────────────────────────────────────────────────────
    def test_branch_user_sees_own_branch_only(self):
        self._need('microfinance')
        ours, theirs = self._loan(), self._loan()
        self._set(theirs, node_id=self.lahore.id)
        self.assertTrue(self._rows(ours, self.viewer))
        self.assertFalse(self._rows(theirs, self.viewer))
        action = self._rows(ours, self.viewer).action_open_source()
        self.assertEqual((action['res_model'], action['res_id']), ('microfinance', ours.id))

    def test_view_built_once_and_readable_without_programs(self):
        Forecast = self.env['planning.cash.forecast']
        self.env.cr.execute("SELECT obj_description('planning_cash_forecast'::regclass, 'pg_class')")
        before = self.env.cr.fetchone()[0]
        Forecast._build_view()
        self.env.cr.execute("SELECT obj_description('planning_cash_forecast'::regclass, 'pg_class')")
        self.assertEqual(self.env.cr.fetchone()[0], before, 'unchanged programs: the view is kept')
        # no program table at all: an empty view with the same columns
        from ..models import cash_forecast
        self.env.cr.execute('SELECT * FROM (%s) s' % cash_forecast.EMPTY)
        self.assertEqual([c.name for c in self.env.cr.description], list(cash_forecast.COLUMNS))
        self.assertEqual(Forecast.search_count([('id', '=', -1)]), 0)

import base64
import io
from datetime import date, timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.bn_stock_location.tests.test_node_access import NodeFixture

from ..models.monthly_planning import period_end


@tagged('post_install', '-at_install')
class PlanningCase(NodeFixture):
    """Plans of the Gulshan and Lahore branches, the five programs that plan
    themselves, planners, a Programs Head and a Finance approver."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        ref = env.ref
        cls.today = fields.Date.context_today(env['planning.line'])
        cls.d = staticmethod(lambda days: cls.today + timedelta(days=days))
        Program = env['planning.program']
        cls.p_welfare = ref('bn_planning.program_welfare')
        cls.p_kitchen = ref('bn_planning.program_kitchen')
        cls.p_ration = ref('bn_planning.program_ration')
        cls.p_mf = ref('bn_planning.program_microfinance')
        assert Program.search_count([('kind', '=', 'auto')]) == 5

        def user(login, *groups, **vals):
            ids = [ref('base.group_user').id, ref('stock.group_stock_user').id, ref('bn_planning.group_planning_root').id]
            ids += [ref('bn_planning.%s' % g).id for g in groups]
            # like a configured user: every product category
            return env['res.users'].with_context(no_reset_password=True).create(dict({
                'name': login, 'login': login, 'groups_id': [(6, 0, ids)], 'all_nodes': True,
                'allowed_product_category_ids': [(6, 0, env['product.category'].search([]).ids)]}, **vals))
        cls.planner = user('pl_user', 'group_planning_user')
        cls.buyer = user('pl_buyer', 'group_planning_user')
        cls.buyer.groups_id = [(4, ref('purchase.group_purchase_user').id)]
        cls.head = user('pl_head', 'group_planning_manager')
        cls.finance = user('pl_finance', 'group_planning_finance')
        cls.auditor = user('pl_audit', 'group_planning_audit')
        cls.branch_planner = user('pl_branch', 'group_planning_user', all_nodes=False,
                                  allowed_node_ids=[(6, 0, cls.gulshan.ids)])

        Product = env['product.product']
        cls.rice = Product.create({'name': 'PL Rice', 'type': 'product', 'standard_price': 100})
        cls.oil = Product.create({'name': 'PL Oil', 'type': 'product', 'standard_price': 50})
        cls.cash_product = Product.create({'name': 'PL Cash Aid', 'type': 'service', 'list_price': 1000})
        cls.cash_product.product_tmpl_id.is_welfare = True
        cls.rice.product_tmpl_id.write({'is_welfare': True, 'is_sadqa_jariya': True})
        cls.donee = env['res.partner'].create({'name': 'PL Donee'})
        cls.cash_category = ref('bn_welfare.disbursement_category_Cash')

    # ── helpers ────────────────────────────────────────────────────────────
    def _plan(self, period='monthly', start=None, warehouse=None, programs=None, user=None, **vals):
        return self.env['monthly.planning'].with_user(user or self.planner).create(dict({
            'period': period, 'from_date': start or self.d(1), 'warehouse_id': (warehouse or self.wh_gulshan).id,
            'program_ids': [(6, 0, programs.ids)] if programs else [],
        }, **vals))

    def _welfare(self, date=None, order_type='one_time', node=None, amount=500, product=None, qty=1):
        welfare = self.env['welfare'].create({'donee_id': self.donee.id, 'order_type': order_type})
        self.env['welfare.line'].create({
            'welfare_id': welfare.id, 'product_id': (product or self.cash_product).id, 'quantity': qty,
            'amount': amount, 'disbursement_category_id': self.cash_category.id, 'collection_point': 'branch',
            'analytic_account_id': (node or self.gulshan).id, 'collection_date': date or self.d(3),
            'recurring_duration': '3_M' if order_type == 'recurring' else False,
        })
        return welfare

    def _line_of(self, record, role='main'):
        return self.env['planning.line'].with_context(active_test=False).search(
            [('source_model', '=', record._name), ('source_id', '=', record.id), ('source_role', '=', role)])

    def _manual(self, plan, product=None, qty=10, date=None, program=None, user=None):
        return self.env['planning.line'].with_user(user or self.planner).create({
            'plan_id': plan.id, 'program_id': (program or self.p_kitchen).id, 'date': date or plan.from_date,
            'product_id': (product or self.rice).id, 'quantity': qty})


@tagged('post_install', '-at_install')
class TestPlans(PlanningCase):

    def test_period_end_dates(self):
        self.assertEqual(period_end('daily', date(2026, 12, 3)), date(2026, 12, 3))
        self.assertEqual(period_end('weekly', date(2026, 12, 3)), date(2026, 12, 9))
        self.assertEqual(period_end('monthly', date(2026, 12, 15)), date(2027, 1, 14))
        self.assertEqual(period_end('monthly', date(2027, 1, 31)), date(2027, 2, 27))
        self.assertEqual(period_end('monthly', date(2028, 1, 31)), date(2028, 2, 28), 'leap year: 29 Feb − 1')
        plan = self._plan('weekly', self.d(2))
        self.assertEqual(plan.to_date, self.d(8))
        plan.write({'period': 'daily'})
        self.assertEqual(plan.to_date, self.d(2), 'end date follows the period, never typed')
        self.assertTrue(plan.name and self.gulshan.name in plan.name)
        self.assertEqual(plan.node_id, self.gulshan)

    def test_same_period_cannot_overlap(self):
        self._plan('monthly', self.d(1))
        with self.assertRaisesRegex(ValidationError, 'cannot overlap'):
            self._plan('monthly', self.d(10))
        # the refused plan's pending computations stay behind the test savepoint
        self.env.transaction.clear()
        self._plan('weekly', self.d(5))  # a week inside a month
        self._plan('monthly', self.d(10), warehouse=self.wh_lahore)  # another branch
        self._plan('daily', self.d(3), programs=self.p_kitchen)
        self._plan('daily', self.d(3), programs=self.p_ration)  # other programs the same day
        with self.assertRaisesRegex(ValidationError, 'cannot overlap'):
            self._plan('daily', self.d(3))  # all programs: overlaps both

    def test_plan_cannot_end_in_the_past(self):
        with self.assertRaisesRegex(ValidationError, 'past'):
            self._plan('daily', self.d(-1))

    def test_copy_to_next_period(self):
        plan = self._plan('weekly', self.d(1), programs=self.p_kitchen | self.p_welfare)
        self._manual(plan, qty=4, date=self.d(3))
        self._welfare(self.d(2))
        welfare = self.env['welfare'].search([], order='id desc', limit=1)
        welfare.state = 'approve'
        self.assertEqual(len(plan.auto_line_ids), 1)
        action = plan.with_user(self.planner).action_copy_next()
        nxt = self.env['monthly.planning'].browse(action['res_id'])
        self.assertEqual(nxt.from_date, self.d(8))
        self.assertEqual(nxt.to_date, self.d(14))
        self.assertEqual(nxt.program_ids, plan.program_ids)
        self.assertEqual(nxt.manual_line_ids.mapped('date'), [self.d(10)])
        self.assertEqual(nxt.manual_line_ids.quantity, 4)
        self.assertFalse(nxt.auto_line_ids, 'program lines are never copied')

    def test_close_cron(self):
        plan = self._plan('daily', self.d(1))
        self.env.cr.execute("UPDATE monthly_planning SET from_date = %s, to_date = %s WHERE id = %s",
                            (self.d(-2), self.d(-2), plan.id))
        plan.invalidate_recordset()
        self.env['monthly.planning']._cron_close_plans()
        self.assertEqual(plan.state, 'closed')
        with self.assertRaisesRegex(UserError, 'closed'):
            plan.with_user(self.head).write({'name': 'x'})
        # a closed plan takes no new line
        welfare = self._welfare(self.d(-2))
        welfare.state = 'approve'
        self.assertFalse(self._line_of(welfare.welfare_line_ids).plan_id)

    def test_only_draft_plans_are_deleted(self):
        draft = self._plan('weekly')
        draft.with_user(self.planner).unlink()  # who creates a plan deletes it while it is a Draft
        self.assertFalse(draft.exists())
        self.env.transaction.clear()
        plan = self._plan('weekly')
        plan.with_user(self.planner).action_submit()
        with self.assertRaisesRegex(UserError, 'Draft'):
            plan.with_user(self.head).unlink()


@tagged('post_install', '-at_install')
class TestAssignment(PlanningCase):

    def test_shortest_open_plan(self):
        welfare = self._welfare(self.d(3))
        welfare.state = 'approve'
        line = self._line_of(welfare.welfare_line_ids)
        self.assertFalse(line.plan_id, 'no plan yet: the line waits')
        month = self._plan('monthly', self.d(1))
        self.assertEqual(line.plan_id, month, 'joins the first plan created that covers it')
        week = self._plan('weekly', self.d(2))
        self.assertEqual(line.plan_id, week, 'the shortest open plan')
        self.assertIn(week, month.child_plan_ids, 'the month lists the week inside it')
        day = self._plan('daily', self.d(3), programs=self.p_kitchen)
        self.assertEqual(line.plan_id, week, 'a plan limited to other programs does not take it')
        day.with_user(self.head).unlink()
        # an approved week keeps its line even when a day plan is created
        week.with_user(self.planner).action_submit()
        week.with_user(self.head).action_approve()
        self._plan('daily', self.d(3))
        self.assertEqual(line.plan_id, week)
        # its date moves out of the week: it leaves it
        welfare.welfare_line_ids.collection_date = self.d(20)
        self.assertEqual(line.plan_id, month)
        self.assertEqual(line.date, self.d(20))

    def test_other_branch(self):
        self._plan('monthly', self.d(1), warehouse=self.wh_lahore)
        welfare = self._welfare(self.d(3))
        welfare.state = 'approve'
        self.assertFalse(self._line_of(welfare.welfare_line_ids).plan_id, 'a plan of its own Branch / Site only')

    def test_deleting_a_plan_frees_its_lines(self):
        month = self._plan('monthly', self.d(1))
        week = self._plan('weekly', self.d(1))
        welfare = self._welfare(self.d(3))
        welfare.state = 'approve'
        line = self._line_of(welfare.welfare_line_ids)
        manual = self._manual(week)
        self.assertEqual(line.plan_id, week)
        week.with_user(self.head).unlink()
        self.assertEqual(line.plan_id, month)
        self.assertFalse(manual.exists())


@tagged('post_install', '-at_install')
class TestSources(PlanningCase):

    def test_welfare_one_time(self):
        plan = self._plan('monthly', self.d(1))
        welfare = self._welfare(self.d(3), amount=700)
        wline = welfare.welfare_line_ids
        self.assertFalse(self._line_of(wline), 'a draft application is not planned')
        welfare.state = 'completed'
        line = self._line_of(wline)
        self.assertEqual((line.status, line.program_id, line.node_id, line.plan_id), ('tentative', self.p_welfare,
                                                                                       self.gulshan, plan))
        self.assertEqual((line.kind, line.direction, line.payment_channel, line.partner_id),
                         ('cash', 'out', 'branch', self.donee))
        welfare.state = 'approve'
        self.assertEqual(line.status, 'planned')
        self.assertEqual(line.amount, wline.total_amount)
        wline.write({'collection_date': self.d(5), 'quantity': 2})
        self.assertEqual((line.date, line.quantity), (self.d(5), 2))
        wline.collection_point = 'bank'
        self.assertEqual(line.payment_channel, 'bank')
        wline.state = 'disbursed'
        self.assertEqual(line.status, 'done')
        wline.state = 'return'
        self.assertEqual(line.status, 'returned')
        wline.state = 'cancel'
        self.assertEqual(line.status, 'cancelled')
        wline.unlink()
        self.assertFalse(line.exists(), 'the program line is deleted: so is its plan line')

    def test_in_kind_line_valued_at_cost_and_no_variance_before_approval(self):
        plan = self._plan('monthly', self.d(1))
        welfare = self._welfare(self.d(3), product=self.rice, qty=3, amount=0)
        welfare.welfare_line_ids.write({
            'disbursement_category_id': self.env['disbursement.category'].create({'name': 'PL In Kind'}).id,
            'amount': 0})
        self.assertEqual(welfare.welfare_line_ids.total_amount, 0, 'in kind without a value in Welfare')
        welfare.state = 'approve'
        line = self._line_of(welfare.welfare_line_ids)
        self.assertEqual((line.kind, line.amount), ('goods', 300), 'in kind: quantity × cost')
        self.assertEqual((line.variance_amount, plan.variance_amount), (0, 0), 'no variance before approval')

    def test_welfare_rejected(self):
        welfare = self._welfare(self.d(3))
        welfare.state = 'mem_approve'
        line = self._line_of(welfare.welfare_line_ids)
        self.assertEqual(line.status, 'tentative')
        welfare.state = 'reject'
        self.assertEqual(line.status, 'cancelled')
        welfare.state = 'draft'
        self.assertFalse(line.exists(), 'back to draft: not planned')

    def test_welfare_recurring_plans_recurring_lines_only(self):
        welfare = self._welfare(self.d(3), order_type='recurring')
        welfare.state = 'approve'
        self.assertFalse(self._line_of(welfare.welfare_line_ids), 'the template line is never planned')
        Recurring = self.env['welfare.recurring.line']
        months = Recurring.create([{
            'welfare_id': welfare.id, 'product_id': self.cash_product.id, 'quantity': 1, 'amount': 300,
            'analytic_account_id': self.gulshan.id, 'collection_date': self.d(3 + 30 * i),
            'disbursement_category_id': self.cash_category.id} for i in range(3)])
        welfare.state = 'recurring'
        lines = self.env['planning.line'].search([('source_model', '=', 'welfare.recurring.line'),
                                                  ('source_id', 'in', months.ids)])
        self.assertEqual(len(lines), 3)
        self.assertEqual(set(lines.mapped('status')), {'planned'})
        self.assertEqual(sum(lines.mapped('amount')), 900)
        months[0].state = 'collected'
        self.assertEqual(self._line_of(months[0]).status, 'done')

    def test_advance_donation(self):
        donation = self.env['advance.donation'].create({'donor_id': self.donee.id})
        donation.node_id = self.gulshan
        dline = self.env['advance.donation.lines'].create({
            'advance_donation_id': donation.id, 'product_id': self.rice.id, 'quantity': 2, 'amount': 400,
            'date': self.d(4)})
        self.assertFalse(self._line_of(dline))
        donation.state = 'approval_1'
        line = self._line_of(dline)
        self.assertEqual((line.status, line.kind, line.amount, line.date), ('tentative', 'goods', 400, self.d(4)))
        donation.state = 'approved'
        self.assertEqual(line.status, 'planned')
        dline.is_disbursed = True
        self.assertEqual(line.status, 'done')
        dline.is_disbursed = False
        donation.state = 'rejected'
        self.assertEqual(line.status, 'cancelled')

    def test_sadqa_jariya(self):
        ref = self.env.ref
        donee = self.env['res.partner'].create({'name': 'PL Institute', 'category_id': [(6, 0, [
            ref('bn_profile_management.donee_partner_category').id,
            ref('bn_profile_management.coorporate_institute_partner_category').id,
            ref('bn_sadqa_e_jariya.sadqa_jariya_partner_category').id])]})
        donee.state = 'register'
        app = self.env['sadqa.jariya'].create({'donee_id': donee.id, 'order_type': 'one_time'})
        sline = self.env['sadqa.jariya.line'].create({
            'application_id': app.id, 'product_id': self.rice.id, 'quantity': 3,
            'analytic_account_id': self.gulshan.id, 'collection_date': self.d(6)})
        app.state = 'hod_approve'
        line = self._line_of(sline)
        self.assertEqual((line.status, line.node_id, line.kind), ('tentative', self.gulshan, 'goods'))
        app.state = 'approve'
        self.assertEqual(line.status, 'planned')
        sline.state = 'disbursed'
        self.assertEqual(line.status, 'done')

    def test_medical_equipment_goods_out_and_deposit_in(self):
        product = self.env['product.product'].create({'name': 'PL Bed', 'type': 'product', 'standard_price': 5000,
                                                      'is_medical_equipment': True})
        category = self.env['medical.equipment.category'].create(
            {'name': 'PL Bed', 'product_id': product.id, 'security_deposit': 1000})
        request = self.env['medical.equipment'].create({'donee_id': self.donee.id, 'actual_amount': 1000,
                                                        'medical_equipment_line_ids': [(0, 0, {
                                                            'medical_equipment_category_id': category.id})]})
        request.node_id = self.gulshan
        mline = request.medical_equipment_line_ids
        request.state = 'ceo_approval'
        goods, deposit = self._line_of(mline), self._line_of(mline, 'deposit')
        self.assertEqual((goods.status, goods.direction, goods.kind, goods.date), ('tentative', 'out', 'goods',
                                                                                     self.today))
        self.assertEqual((deposit.direction, deposit.kind, deposit.amount), ('in', 'cash', mline.security_deposit))
        request.state = 'approved'
        self.assertEqual((goods.status, deposit.status), ('planned', 'planned'))
        request.state = 'sd_received'
        self.assertEqual((goods.status, deposit.status), ('planned', 'done'))
        request.state = 'validate'
        self.assertEqual(goods.status, 'done')

    def test_microfinance_asset_out_instalments_in(self):
        env = self.env
        scheme = env['microfinance.scheme'].create({'name': 'PL Scheme', 'prefix': 'PLS/', 'installment_type': 'monthly'})
        scheme_line = env['microfinance.scheme.line'].create(
            {'microfinance_scheme_id': scheme.id, 'name': 'Bike', 'asset_type': 'movable_asset'})
        bike = env['product.product'].create({'name': 'PL Bike', 'type': 'product', 'list_price': 120000,
                                              'is_microfinance': True})
        loan = env['microfinance'].create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': scheme.id, 'microfinance_scheme_line_id': scheme_line.id,
            'product_id': bike.id, 'warehouse_location_id': self.wh_gulshan.lot_stock_id.id,
            'delivery_date': self.d(5)})
        self.assertFalse(self._line_of(loan))
        loan.state = 'hod_approve'
        asset = self._line_of(loan)
        self.assertEqual((asset.status, asset.direction, asset.kind, asset.node_id, asset.date),
                         ('tentative', 'out', 'goods', self.gulshan, self.d(5)))
        loan.state = 'approve'
        self.assertEqual(asset.status, 'planned')
        inst = env['microfinance.line'].create([{'microfinance_id': loan.id, 'due_date': self.d(30 * i),
                                                 'amount': 10000, 'payment_type': 'installment'} for i in (1, 2)])
        lines = env['planning.line'].search([('source_model', '=', 'microfinance.line'), ('source_id', 'in', inst.ids)])
        self.assertEqual(set(lines.mapped('direction')), {'in'})
        self.assertEqual(set(lines.mapped('kind')), {'cash'})
        self.assertEqual(sum(lines.mapped('cash_in')), 20000)
        loan.state = 'treasury'  # a cash loan's bill not paid yet: still to give
        self.assertEqual(asset.status, 'planned')
        loan.state = 'done'  # delivered, instalments computed: being repaid
        self.assertEqual(asset.status, 'done')
        self.assertEqual(set(lines.mapped('status')), {'planned'}, 'Done: the instalments are expected')
        inst[0].state = 'paid'
        self.assertEqual(self._line_of(inst[0]).status, 'done')
        loan.state = 'in_recovery'
        self.assertEqual(self._line_of(inst[1]).status, 'planned', 'overdue: still expected')
        loan.state = 'right_granted'
        self.assertEqual(self._line_of(inst[1]).status, 'cancelled', 'written off: the unpaid instalment is not due')
        self.assertEqual(self._line_of(inst[0]).status, 'done')

    def test_microfinance_one_plan_line_per_product(self):
        env = self.env
        scheme = env['microfinance.scheme'].create({'name': 'PL Scheme 2', 'prefix': 'PLS2/', 'installment_type': 'monthly'})
        scheme_line = env['microfinance.scheme.line'].create(
            {'microfinance_scheme_id': scheme.id, 'name': 'Solar', 'asset_type': 'movable_asset'})
        Product = env['product.product']
        plate = Product.create({'name': 'PL Plate', 'type': 'product', 'list_price': 30000, 'is_microfinance': True})
        battery = Product.create({'name': 'PL Battery', 'type': 'product', 'list_price': 40000, 'is_microfinance': True})
        loan = env['microfinance'].create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': scheme.id, 'microfinance_scheme_line_id': scheme_line.id,
            'warehouse_location_id': self.wh_gulshan.lot_stock_id.id, 'delivery_date': self.d(5),
            'product_line_ids': [(0, 0, {'product_id': plate.id, 'quantity': 2}),
                                 (0, 0, {'product_id': battery.id, 'quantity': 1})]})
        loan.state = 'hod_approve'
        lines = env['planning.line'].search([('source_model', '=', 'microfinance'), ('source_id', '=', loan.id)])
        self.assertEqual(sorted(lines.mapped(lambda l: (l.product_id.name, l.quantity))),
                         [('PL Battery', 1.0), ('PL Plate', 2.0)], 'each product is planned out')
        self.assertEqual(set(lines.mapped('direction')), {'out'})
        # the HOD varies the products: the plan follows
        loan.product_line_ids.filtered(lambda l: l.product_id == plate).sudo().quantity = 3
        lines = env['planning.line'].search([('source_model', '=', 'microfinance'), ('source_id', '=', loan.id)])
        self.assertEqual(lines.filtered(lambda l: l.product_id == plate).quantity, 3)
        loan.product_line_ids.filtered(lambda l: l.product_id == battery).sudo().unlink()
        lines = env['planning.line'].search([('source_model', '=', 'microfinance'), ('source_id', '=', loan.id),
                                             ('status', '!=', 'cancelled')])
        self.assertEqual(lines.product_id, plate)

    def test_resync_repairs_missed_updates(self):
        welfare = self._welfare(self.d(3))
        welfare.state = 'approve'
        line = self._line_of(welfare.welfare_line_ids)
        self.env.cr.execute('UPDATE welfare_line SET quantity = 9 WHERE id = %s', welfare.welfare_line_ids.ids)
        self.env.cr.execute('DELETE FROM planning_line WHERE id = %s', line.ids)
        self.env.invalidate_all()
        self.env['planning.line']._cron_resync()
        line = self._line_of(welfare.welfare_line_ids)
        self.assertEqual((line.quantity, line.status), (9, 'planned'))

    def test_deleted_application_leaves_the_plan(self):
        welfare = self._welfare(self.d(3))
        welfare.state = 'reject'  # Welfare deletes Draft or Rejected applications only
        line = self._line_of(welfare.welfare_line_ids)
        self.assertEqual(line.status, 'cancelled')
        welfare.unlink()
        self.assertFalse(line.exists())


@tagged('post_install', '-at_install')
class TestApproval(PlanningCase):

    def test_weekly_approval_and_freeze(self):
        plan = self._plan('weekly', self.d(1))
        manual = self._manual(plan, qty=10)
        welfare = self._welfare(self.d(2), amount=500)
        welfare.state = 'approve'
        tentative = self._welfare(self.d(2), amount=999)
        tentative.state = 'completed'
        auto = self._line_of(welfare.welfare_line_ids)
        with self.assertRaises(AccessError):
            plan.with_user(self.planner).action_approve()
        with self.assertRaisesRegex(UserError, 'cannot be approved'):
            plan.with_user(self.head).action_approve()  # weekly: submitted first
        plan.with_user(self.planner).action_submit()
        plan.with_user(self.head).action_approve()
        self.assertEqual(plan.state, 'approved')
        self.assertEqual((manual.planned_qty, manual.planned_amount, manual.frozen), (10, 1000, True))
        self.assertEqual(auto.planned_amount, auto.amount)
        self.assertEqual(plan.planned_amount, 1000 + auto.amount, 'tentative lines never count')
        # later changes show as variance
        welfare.welfare_line_ids.quantity = 2
        self.assertEqual(auto.variance_amount, auto.amount - auto.planned_amount)
        self.assertNotEqual(auto.variance_amount, 0)
        # a line planned after approval is flagged
        tentative.state = 'approve'
        late = self._line_of(tentative.welfare_line_ids)
        self.assertEqual(late.plan_id, plan)
        self.assertTrue(late.added_after_approval)
        self.assertEqual(late.planned_amount, 0)
        # manual lines are frozen with the plan
        with self.assertRaisesRegex(UserError, 'no longer be changed'):
            manual.with_user(self.planner).write({'quantity': 5})
        manual.with_user(self.planner).action_mark_done()
        self.assertEqual(manual.status, 'done')
        with self.assertRaises(UserError):
            self._manual(plan)
        # back to Draft: a reason, the figures unfrozen
        with self.assertRaises(AccessError):
            plan.with_user(self.planner).action_reset_draft_wizard()
        wizard = self.env['planning.reset.wizard'].with_user(self.head).create(
            {'plan_ids': [(6, 0, plan.ids)], 'reason': 'Ration changed'})
        wizard.action_confirm()
        self.assertEqual(plan.state, 'draft')
        self.assertFalse(manual.frozen)
        self.assertIn('Ration changed', plan.message_ids[0].body)

    def test_daily_one_click(self):
        plan = self._plan('daily', self.d(1))
        plan.with_user(self.head).action_approve()
        self.assertEqual(plan.state, 'approved')

    def test_monthly_needs_programs_head_then_finance(self):
        plan = self._plan('monthly', self.d(1))
        self._manual(plan, qty=1)
        plan.with_user(self.planner).action_submit()
        with self.assertRaises(AccessError):
            plan.with_user(self.finance).action_approve()
        plan.with_user(self.head).action_approve()
        self.assertEqual(plan.state, 'finance')
        self.assertEqual(plan.first_approved_by_id, self.head)
        self.assertFalse(plan.manual_line_ids.frozen, 'frozen at the final approval')
        with self.assertRaises(AccessError):
            plan.with_user(self.head).action_finance_approve()
        plan.with_user(self.finance).action_finance_approve()
        self.assertEqual((plan.state, plan.approved_by_id), ('approved', self.finance))
        self.assertTrue(plan.manual_line_ids.frozen)

    def test_automatic_lines_are_read_only(self):
        plan = self._plan('monthly', self.d(1))
        welfare = self._welfare(self.d(3))
        welfare.state = 'approve'
        auto = self._line_of(welfare.welfare_line_ids)
        self.assertEqual(auto.plan_id, plan)
        with self.assertRaisesRegex(UserError, 'correct it there'):
            auto.with_user(self.planner).write({'quantity': 3})
        with self.assertRaisesRegex(UserError, 'program'):
            auto.with_user(self.planner).unlink()
        with self.assertRaises(UserError):
            auto.with_user(self.planner).action_mark_done()

    def test_manual_line_checks(self):
        plan = self._plan('weekly', self.d(1), programs=self.p_kitchen)
        with self.assertRaisesRegex(ValidationError, 'outside the plan'):
            self._manual(plan, date=self.d(20))
        with self.assertRaisesRegex(ValidationError, 'limited to'):
            self._manual(plan, program=self.p_ration)
        with self.assertRaisesRegex(ValidationError, 'plans itself'):
            self.env['planning.line'].with_user(self.planner).create({
                'plan_id': plan.id, 'program_id': self.p_welfare.id, 'date': self.d(2), 'product_id': self.rice.id,
                'quantity': 1})
        line = self._manual(plan, qty=3)
        self.assertEqual(line.amount, 300, 'quantity × product cost')
        self.assertEqual(line.location_id, plan.location_dest_id)
        line.with_user(self.planner).quantity = 5
        self.assertEqual(line.amount, 500)


@tagged('post_install', '-at_install')
class TestOutputs(PlanningCase):

    def test_purchase_requisition_full_then_difference(self):
        self.env['stock.quant']._update_available_quantity(self.rice, self.wh_gulshan.lot_stock_id, 4)
        plan = self._plan('weekly', self.d(1))
        a = self._manual(plan, qty=10)
        b = self._manual(plan, qty=5, date=self.d(2))
        oil = self._manual(plan, product=self.oil, qty=2)
        oil.with_user(self.planner).action_cancel()  # a cancelled line is not bought
        action = plan.with_user(self.planner).action_shortfall()
        refused = self.env['monthly.planning.pr.wizard'].with_user(self.planner).with_context(action['context']).create({})
        with self.assertRaisesRegex(UserError, 'Purchase rights'):
            refused.action_confirm()
        wizard = self.env['monthly.planning.pr.wizard'].with_user(self.buyer).with_context(
            action['context']).create({})
        self.assertEqual(wizard.mode, 'full')
        self.assertEqual(len(wizard.line_ids), 1)
        wline = wizard.line_ids
        self.assertEqual((wline.demand_qty, wline.on_hand_qty, wline.order_qty), (15, 4, 11))
        result = wizard.action_confirm()
        pr = self.env['purchase.requisition'].browse(result['res_id'])
        self.assertEqual(pr.line_ids.product_qty, 11)
        self.assertEqual((a | b).mapped('purchase_requisition_id'), pr)
        # full again: refused; difference: only what is missing
        with self.assertRaisesRegex(ValidationError, 'Difference'):
            self.env['monthly.planning.pr.wizard'].with_user(self.buyer).with_context(
                planning_line_ids=(a | b).ids, default_mode='full').create({})
        plan.manual_line_ids.filtered(lambda l: l == a).with_user(self.planner).write({'quantity': 20})
        wizard = self.env['monthly.planning.pr.wizard'].with_user(self.buyer).with_context(
            planning_line_ids=(a | b).ids, default_mode='difference').create({})
        self.assertEqual((wizard.line_ids.demand_qty, wizard.line_ids.already_ordered_qty,
                          wizard.line_ids.order_qty), (25, 11, 10))
        wizard.action_confirm()
        self.assertEqual(len(a.purchase_requisition_ids), 2)

    def test_own_stock_first_then_transfer_then_purchase(self):
        """Gulshan needs 50 and has 10; Lahore has 70 free with 25 planned:
        45 spare. Gulshan's own 10 first, 40 transferred from Lahore, nothing
        bought; with Transfer Qty lowered to 30, 10 are bought."""
        Quant = self.env['stock.quant']
        Quant._update_available_quantity(self.rice, self.wh_gulshan.lot_stock_id, 10)
        Quant._update_available_quantity(self.rice, self.wh_lahore.lot_stock_id, 70)
        lahore_plan = self._plan('weekly', self.d(1), warehouse=self.wh_lahore)
        self._manual(lahore_plan, qty=25)
        plan = self._plan('weekly', self.d(1))
        line = self._manual(plan, qty=50)
        self.assertEqual((line.covered_qty, line.short_qty), (10, 40))
        action = plan.with_user(self.planner).action_shortfall()
        wizard = self.env['monthly.planning.pr.wizard'].with_user(self.buyer).with_context(action['context']).create({})
        wline = wizard.line_ids
        self.assertEqual(wline.warehouse_id, self.wh_gulshan)
        self.assertEqual((wline.on_hand_qty, wline.need_qty, wline.available_elsewhere_qty,
                          wline.transfer_qty, wline.order_qty), (10, 40, 45, 40, 0))
        result = wizard.action_confirm()
        self.assertEqual(result['res_model'], 'stock.picking', 'only a transfer: nothing to buy')
        picking = line.supply_picking_ids
        self.assertEqual(len(picking), 1)
        self.assertEqual(picking.location_id, self.wh_lahore.lot_stock_id)
        self.assertEqual(picking.location_dest_id, self.wh_gulshan.lot_stock_id)
        self.assertEqual(picking.move_ids.product_uom_qty, 40)
        self.assertEqual(picking.state, 'assigned', 'reserved at once at Lahore')
        self.assertFalse(line.purchase_requisition_ids)
        # Lahore's spare is now reserved: a second wizard finds only 5 there
        other = self._plan('daily', self.d(1), warehouse=self.wh_gulshan, programs=self.p_ration)
        line2 = self._manual(other, qty=12, program=self.p_ration)
        wizard = self.env['monthly.planning.pr.wizard'].with_user(self.buyer).with_context(
            planning_line_ids=line2.ids, default_mode='full').create({})
        self.assertEqual((wizard.line_ids.need_qty, wizard.line_ids.available_elsewhere_qty,
                          wizard.line_ids.transfer_qty, wizard.line_ids.order_qty), (12, 5, 5, 7))
        wizard.line_ids.transfer_qty = 3
        wizard.line_ids._onchange_transfer_qty()
        self.assertEqual(wizard.line_ids.order_qty, 9)
        result = wizard.action_confirm()
        pr = self.env['purchase.requisition'].browse(result['res_id'])
        self.assertEqual(pr.line_ids.product_qty, 9)
        self.assertEqual(pr.line_ids.product_uom_id, self.rice.uom_id)
        self.assertEqual(line2.supply_picking_ids.move_ids.product_uom_qty, 3)

    def test_transfer_refused_when_spare_is_gone(self):
        Quant = self.env['stock.quant']
        Quant._update_available_quantity(self.rice, self.wh_lahore.lot_stock_id, 20)
        plan = self._plan('weekly', self.d(1))
        line = self._manual(plan, qty=20)
        wizard = self.env['monthly.planning.pr.wizard'].with_user(self.buyer).with_context(
            planning_line_ids=line.ids, default_mode='full').create({})
        self.assertEqual(wizard.line_ids.transfer_qty, 20)
        Quant._update_available_quantity(self.rice, self.wh_lahore.lot_stock_id, -15)  # used meanwhile
        self.env.invalidate_all()
        with self.assertRaisesRegex(ValidationError, 'only 5'):
            wizard.action_confirm()

    def test_two_lines_never_count_the_same_stock(self):
        self.env['stock.quant']._update_available_quantity(self.rice, self.wh_gulshan.lot_stock_id, 8)
        plan = self._plan('weekly', self.d(1))
        first = self._manual(plan, qty=5, date=self.d(1))
        second = self._manual(plan, qty=5, date=self.d(2))
        self.assertEqual((first.covered_qty, first.short_qty), (5, 0))
        self.assertEqual((second.covered_qty, second.short_qty), (3, 2))
        self.assertEqual(first.on_hand_qty, second.on_hand_qty, 'on hand is the same figure on both')

    def test_tentative_never_purchased(self):
        plan = self._plan('monthly', self.d(1))
        welfare = self._welfare(self.d(3), product=self.rice, qty=5)
        welfare.state = 'completed'
        self.assertEqual(plan.line_ids.status, 'tentative')
        with self.assertRaisesRegex(UserError, 'No planned goods'):
            plan.with_user(self.planner).action_shortfall()

    def test_transfer_job(self):
        plan = self._plan('daily', self.d(1))
        storage = self.env['stock.location'].create({'name': 'PL Kitchen', 'usage': 'internal',
                                                     'location_id': self.wh_gulshan.view_location_id.id})
        line = self._manual(plan, qty=6)
        line.with_user(self.planner).location_id = storage
        self._manual(plan, qty=1, product=self.oil)  # to the plan's destination: same as source, no move
        Plan = self.env['monthly.planning']
        Plan._cron_generate_internal_transfers()
        self.assertFalse(line.transfer_picking_id, 'not approved: no transfer')
        plan.with_user(self.head).action_approve()
        Plan._cron_generate_internal_transfers()
        picking = line.transfer_picking_id
        self.assertTrue(picking)
        self.assertEqual((picking.location_id, picking.location_dest_id), (self.wh_gulshan.lot_stock_id, storage))
        self.assertEqual(picking.move_ids.product_uom_qty, 6)
        Plan._cron_generate_internal_transfers()
        self.assertEqual(self.env['stock.picking'].search_count([('origin', 'like', plan.name)]), 1, 'once')

    def test_cash_forecast_totals(self):
        welfare_lines = [self._welfare(self.d(day), amount=100 * day) for day in (2, 9, 40)]
        for welfare in welfare_lines:
            welfare.state = 'approve'
        tentative = self._welfare(self.d(3), amount=5000)
        tentative.state = 'completed'
        Line = self.env['planning.line']
        domain = [('kind', '=', 'cash'), ('program_id', '=', self.p_welfare.id), ('status', '!=', 'tentative'),
                  ('source_model', '=', 'welfare.line')]
        lines = Line.search(domain)
        self.assertEqual(sum(lines.mapped('cash_out')), sum(l.amount for l in lines))
        for interval in ('day', 'week', 'month'):
            groups = Line.read_group(domain, ['cash_out:sum'], ['date:%s' % interval])
            self.assertAlmostEqual(sum(g['cash_out'] for g in groups), sum(lines.mapped('cash_out')))

    def test_dashboard(self):
        self._plan('monthly', self.d(1))
        late = self._welfare(self.d(3))
        late.state = 'approve'
        self.env.cr.execute('UPDATE planning_line SET date = %s WHERE source_id = %s AND source_model = %s',
                            (self.d(-2), late.welfare_line_ids.id, 'welfare.line'))
        self.env.invalidate_all()
        soon = self._welfare(self.d(4))
        soon.state = 'approve'
        waiting = self._welfare(self.d(5))
        waiting.state = 'completed'
        dash = self.env['planning.dashboard'].with_user(self.planner).create({'node_id': self.gulshan.id})
        self.assertEqual((dash.overdue_count, dash.next7_count, dash.tentative_count), (1, 1, 1))
        self.assertIn('Welfare', dash.summary_html)
        action = dash.action_open_overdue()
        self.assertEqual(self.env['planning.line'].search_count(action['domain']), 1)

    def test_excel_import(self):
        import openpyxl
        plan = self._plan('weekly', self.d(1), programs=self.p_kitchen)
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = 'Kitchen Planning'
        sheet.append(['Date', 'Product', 'Quantity'])
        sheet.append([self.d(2), 'PL Rice', 7])
        sheet.append([self.d(30), 'PL Rice', 1])  # outside the plan
        sheet.append([self.d(2), 'No Such Product', 1])
        other = book.create_sheet('Ration')  # not a program of this plan
        other.append(['Date', 'Product', 'Quantity'])
        other.append([self.d(2), 'PL Rice', 3])
        data = io.BytesIO()
        book.save(data)
        wizard = self.env['import.monthly.planning.wizard'].with_user(self.planner).create({
            'monthly_planning_id': plan.id, 'file_data': base64.b64encode(data.getvalue())})
        result = wizard.action_import()
        self.assertIn('Created: 1', result['params']['message'])
        self.assertEqual(plan.manual_line_ids.mapped('quantity'), [7])
        self.assertEqual(plan.manual_line_ids.program_id, self.p_kitchen)


@tagged('post_install', '-at_install')
class TestAccess(PlanningCase):

    def test_branch_user_sees_own_plans_and_lines(self):
        ours = self._plan('monthly', self.d(1))
        theirs = self._plan('monthly', self.d(1), warehouse=self.wh_lahore)
        self._welfare(self.d(3)).state = 'approve'
        self._welfare(self.d(3), node=self.lahore).state = 'approve'
        Plan = self.env['monthly.planning'].with_user(self.branch_planner)
        self.assertEqual(Plan.search([('id', 'in', (ours | theirs).ids)]), ours)
        lines = self.env['planning.line'].with_user(self.branch_planner).search([('program_id', '=', self.p_welfare.id)])
        self.assertEqual(lines.node_id, self.gulshan)
        self.assertEqual(self.env['planning.line'].with_user(self.head).search_count(
            [('program_id', '=', self.p_welfare.id)]), 2, 'national: every branch')

    def test_auditor_reads_only(self):
        plan = self._plan('monthly', self.d(1))
        self.assertEqual(self.env['monthly.planning'].with_user(self.auditor).browse(plan.id).name, plan.name)
        with self.assertRaises(AccessError):
            plan.with_user(self.auditor).write({'name': 'x'})
        with self.assertRaises(AccessError):
            self._plan('weekly', self.d(40), user=self.auditor)

    def test_delete_draft_plan(self):
        month = self._plan('monthly', self.d(1))
        week = self._plan('weekly', self.d(1))
        manual = self._manual(week)
        welfare = self._welfare(self.d(3))
        welfare.state = 'approve'
        auto = self._line_of(welfare.welfare_line_ids)
        self.assertEqual(auto.plan_id, week)
        week.with_user(self.head).unlink()
        self.assertEqual(auto.plan_id, month, 'its program lines go to the next plan covering them')
        self.assertFalse(manual.exists(), 'its manual lines are deleted with it')


@tagged('post_install', '-at_install')
class TestSchedules(PlanningCase):
    """Plan Schedules create the daily, weekly and monthly plans, and the
    program lines (Welfare, Microfinance) land in them."""

    def _schedule(self, period, warehouses=None, programs=None, **vals):
        vals = dict({'period': period, 'warehouse_ids': [(6, 0, (warehouses or self.wh_gulshan).ids)]}, **vals)
        if programs:
            vals['program_ids'] = [(6, 0, programs.ids)]
        return self.env['planning.schedule'].with_user(self.head).create(vals)

    def _microfinance(self, date):
        env = self.env
        scheme = env['microfinance.scheme'].create({'name': 'PS Scheme', 'prefix': 'PSS/', 'installment_type': 'monthly'})
        scheme_line = env['microfinance.scheme.line'].create(
            {'microfinance_scheme_id': scheme.id, 'name': 'Solar', 'asset_type': 'movable_asset'})
        plate = env['product.product'].create(
            {'name': 'PS Plate', 'type': 'product', 'list_price': 30000, 'is_microfinance': True})
        loan = env['microfinance'].create({
            'donee_id': self.donee.id, 'microfinance_scheme_id': scheme.id, 'microfinance_scheme_line_id': scheme_line.id,
            'warehouse_location_id': self.wh_gulshan.lot_stock_id.id, 'delivery_date': date,
            'product_line_ids': [(0, 0, {'product_id': plate.id, 'quantity': 1})]})
        loan.state = 'hod_approve'
        return self.env['planning.line'].search([('source_model', '=', 'microfinance'), ('source_id', '=', loan.id)])

    def test_dates_of_each_period(self):
        wed = date(2026, 12, 2)  # a Wednesday
        daily = self._schedule('daily', periods_ahead=3)
        self.assertEqual(daily._starts(wed), [wed, date(2026, 12, 3), date(2026, 12, 4)])
        weekly = self._schedule('weekly', weekday='0', periods_ahead=2)
        self.assertEqual(weekly._starts(wed), [date(2026, 11, 30), date(2026, 12, 7)], 'weeks start on Monday')
        weekly.weekday = '2'
        self.assertEqual(weekly._starts(wed)[0], wed)
        monthly = self._schedule('monthly', month_day=15, periods_ahead=2)
        self.assertEqual(monthly._starts(wed), [date(2026, 11, 15), date(2026, 12, 15)])
        monthly.month_day = 1
        self.assertEqual(monthly._starts(wed), [date(2026, 12, 1), date(2027, 1, 1)])
        self.assertEqual(len(monthly.upcoming.splitlines()), 2, 'the next plans are shown')

    def test_defaults_and_limits(self):
        self.assertEqual(self._schedule('daily').periods_ahead, 7)
        self.assertEqual(self._schedule('weekly').periods_ahead, 2)
        self.assertEqual(self._schedule('monthly').periods_ahead, 1)
        typed = self.env['planning.type'].create({'name': 'PS Food', 'program_ids': [(6, 0, self.p_kitchen.ids)]})
        schedule = self._schedule('daily', planning_type_id=typed.id)
        self.assertEqual(schedule.program_ids, self.p_kitchen, 'the type fills the programs')
        self.assertEqual(schedule.name, 'Daily plan: PS Food')
        with self.assertRaises(ValidationError):
            self._schedule('monthly', month_day=30)
        with self.assertRaises(ValidationError):
            self._schedule('weekly', periods_ahead=20)

    def test_weekly_schedule_creates_plans_once_per_warehouse(self):
        schedule = self._schedule('weekly', self.wh_gulshan | self.wh_lahore, self.p_welfare,
                                  weekday=str(self.today.weekday()))
        schedule.with_user(self.head).action_create_plans()
        plans = schedule.plan_ids
        self.assertEqual(len(plans), 4, '2 weeks x 2 warehouses')
        self.assertEqual(set(plans.mapped('period')), {'weekly'})
        self.assertEqual(set(plans.mapped('state')), {'draft'})
        self.assertEqual(sorted(set(plans.mapped('from_date'))), [self.today, self.d(7)])
        self.assertEqual(plans.program_ids, self.p_welfare)
        self.assertEqual(schedule.plan_count, 4)
        # run again (the nightly job): nothing new
        self.assertFalse(self.env['planning.schedule']._cron_create_plans())
        self.assertEqual(len(schedule.plan_ids), 4)
        self.assertIn('0 plan(s) created', schedule.last_result)
        self.assertFalse(schedule.message_ids.tracking_value_ids.filtered(
            lambda t: t.field_id.name in ('last_run', 'last_result')), 'the run log stays out of the chatter')

    def test_welfare_and_microfinance_lines_land_in_scheduled_plans(self):
        welfare = self._welfare(self.d(3))
        welfare.state = 'approve'
        w_line = self._line_of(welfare.welfare_line_ids)
        mf_lines = self._microfinance(self.d(5))
        self.assertTrue(mf_lines)
        self.assertFalse(w_line.plan_id, 'no plan yet: the line waits')
        waiting = self.p_welfare.waiting_count
        self.assertGreaterEqual(waiting, 1)

        daily = self._schedule('daily', programs=self.p_welfare)
        monthly = self._schedule('monthly', month_day=min(self.today.day, 28))
        (daily | monthly)._create_plans()
        self.assertEqual(w_line.plan_id.schedule_id, daily, 'Welfare goes to its daily plan')
        self.assertEqual(w_line.plan_id.from_date, self.d(3))
        self.assertEqual(mf_lines.plan_id.schedule_id, monthly, 'Microfinance (not daily) goes to the monthly plan')
        self.p_welfare.invalidate_recordset(['waiting_count'])
        self.assertEqual(self.p_welfare.waiting_count, waiting - 1)

    def test_clashing_plan_is_skipped(self):
        existing = self._plan('weekly', self.today, programs=self.p_welfare)
        schedule = self._schedule('weekly', programs=self.p_welfare, weekday=str(self.today.weekday()))
        new = schedule._create_plans()
        self.assertEqual(new.mapped('from_date'), [self.d(7)], 'the week already planned is left alone')
        self.assertIn(existing.display_name, schedule.last_result)
        # another program does not clash
        other = self._schedule('weekly', programs=self.p_kitchen, weekday=str(self.today.weekday()))
        self.assertEqual(len(other._create_plans()), 2)

    def test_warehouse_without_branch_and_paused(self):
        bare = self.env['stock.warehouse'].create({'name': 'PS Bare', 'code': 'PSB'})
        schedule = self._schedule('daily', bare, periods_ahead=1)
        self.assertFalse(schedule._create_plans())
        self.assertIn('no Branch / Site', schedule.last_result)
        paused = self._schedule('daily', periods_ahead=1, active=False)
        self.assertFalse(paused._create_plans())

    def test_access(self):
        schedule = self._schedule('daily', periods_ahead=1)
        schedule.with_user(self.planner).read(['name'])
        with self.assertRaises(AccessError):
            schedule.with_user(self.planner).action_create_plans()
        with self.assertRaises(AccessError):
            self.env['planning.schedule'].with_user(self.planner).create(
                {'period': 'daily', 'warehouse_ids': [(6, 0, self.wh_gulshan.ids)]})

    def test_program_setup_helpers(self):
        self.assertIn('Automatic', self.p_welfare.how_it_works)
        self.assertIn('Manual', self.p_kitchen.how_it_works)
        action = self.p_kitchen.with_user(self.head).action_new_schedule()
        self.assertEqual(action['context']['default_period'], 'daily')
        schedule = self.env['planning.schedule'].with_user(self.head).with_context(action['context']).create(
            {'warehouse_ids': [(6, 0, self.wh_gulshan.ids)]})
        self.assertEqual((schedule.period, schedule.program_ids, schedule.periods_ahead),
                         ('daily', self.p_kitchen, 7))
        self.assertEqual(self.p_kitchen.schedule_count, 1)

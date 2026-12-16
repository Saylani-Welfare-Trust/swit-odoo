import base64
import io
from datetime import date, timedelta
from itertools import count

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.bn_stock_location.tests.test_node_access import NodeFixture

from ..models.monthly_planning import period_end
from ..models.planning_product import share_out

SOURCE_IDS = count(1)


@tagged('post_install', '-at_install')
class PlanningCase(NodeFixture):
    """Location plans of Gulshan, Johar and Lahore, a central store they are
    supplied from, planners, a Manager and an HOD."""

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
        # the tests give Kitchen program lines of their own: plan it from them and
        # let planners add products (Both)
        cls.p_kitchen.write({'kind': 'auto', 'planning_mode': 'both'})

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
        cls.hod = user('pl_hod', 'group_planning_hod')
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

        cls.central = env['stock.warehouse'].create({'name': 'PL Central Store', 'code': 'PLC'})
        cls.store = cls.central.lot_stock_id
        cls.p_kitchen.source_location_id = cls.store
        cls.p_ration.source_location_id = cls.store

    # ── helpers ────────────────────────────────────────────────────────────
    def _plan(self, program=None, warehouse=None, period='monthly', start=None, user=None, **vals):
        return self.env['monthly.planning'].with_user(user or self.planner).create(dict({
            'program_id': (program or self.p_kitchen).id, 'period': period, 'from_date': start or self.d(1),
            'location_dest_id': (warehouse or self.wh_gulshan).lot_stock_id.id}, **vals))

    def _demand(self, product, qty, node=None, program=None, day=3, status='planned'):
        """A goods line of a program (as a program adapter makes it)."""
        return self.env['planning.line'].with_context(planning_sync=True).create({
            'program_id': (program or self.p_kitchen).id, 'source_model': 'pl.test', 'source_id': next(SOURCE_IDS),
            'source_role': 'main', 'source_name': 'PL test', 'source_node_id': (node or self.gulshan).id,
            'product_id': product.id, 'quantity': qty, 'date': self.d(day), 'status': status, 'kind': 'goods',
            'direction': 'out'})

    def _stock(self, product, location, qty):
        self.env['stock.quant']._update_available_quantity(product, location, qty)

    def _line(self, plan, product=None):
        return plan.product_line_ids.filtered(lambda l: l.product_id == (product or self.rice))

    def _request(self, plan, qty, product=None, user=None):
        line = self._line(plan, product)
        if line:
            line.with_user(user or self.planner).requested_qty = qty
        else:
            line = self.env['monthly.planning.product'].with_user(user or self.planner).create(
                {'plan_id': plan.id, 'product_id': (product or self.rice).id, 'requested_qty': qty})
        return line

    def _approved(self, quantities, hod_qty=None, product=None):
        """Location plans (warehouse → requested) confirmed, approved by the
        Manager, then by the HOD (hod_qty: the HOD's figure). Returns
        (consolidated, plans)."""
        plans = self.env['monthly.planning']
        for warehouse, qty in quantities:
            plan = self._plan(warehouse=warehouse)
            self._request(plan, qty, product)
            plan.with_user(self.planner).action_submit()
            plans |= plan
        cons = plans.consolidated_id
        cons.with_user(self.head).action_approve()
        if hod_qty is not None:
            self._line(cons, product).with_user(self.hod).approved_qty = hod_qty
        cons.with_user(self.hod).action_hod_approve()
        return cons, plans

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


@tagged('post_install', '-at_install')
class TestShareOut(PlanningCase):

    def test_share_out(self):
        self.assertEqual(share_out(750, [500, 500, 500], 1), [250, 250, 250], 'the example: 1500 → 750')
        self.assertEqual(share_out(1500, [500, 500, 500], 1), [500, 500, 500])
        self.assertEqual(share_out(100, [1, 1, 1], 1), [34, 33, 33], 'the step left goes to the first')
        self.assertEqual(share_out(10, [1, 2, 3], 1), [2, 3, 5], 'largest remainders; adds up exactly')
        self.assertEqual(sum(share_out(997, [123, 456, 789], 1)), 997)
        self.assertEqual(share_out(9, [0, 0, 0], 1), [3, 3, 3], 'no weight: equal')
        self.assertEqual(share_out(1, [0.5, 0.5], 0.01), [0.5, 0.5], 'kg in steps of 0.01')
        self.assertEqual(share_out(900, [300, 600], 1), [300, 600], 'HOD raises it too')
        self.assertEqual(share_out(5, [], 1), [])


@tagged('post_install', '-at_install')
class TestPlans(PlanningCase):

    def test_period_end_dates(self):
        self.assertEqual(period_end('daily', date(2026, 12, 3)), date(2026, 12, 3))
        self.assertEqual(period_end('weekly', date(2026, 12, 3)), date(2026, 12, 9))
        self.assertEqual(period_end('monthly', date(2026, 12, 15)), date(2027, 1, 14))
        self.assertEqual(period_end('monthly', date(2028, 1, 31)), date(2028, 2, 28), 'leap year: 29 Feb − 1')
        plan = self._plan(period='weekly', start=self.d(2))
        self.assertEqual(plan.to_date, self.d(8))
        self.assertEqual((plan.plan_kind, plan.program_ids, plan.node_id), ('location', self.p_kitchen, self.gulshan))
        self.assertEqual(plan.location_dest_id, self.wh_gulshan.lot_stock_id)
        self.assertTrue(plan.name and self.gulshan.name in plan.name)

    def test_a_plan_needs_a_program_and_cannot_overlap(self):
        with self.assertRaises(ValidationError):
            self.env['monthly.planning'].with_user(self.planner).create(
                {'period': 'monthly', 'from_date': self.d(1), 'warehouse_id': self.wh_gulshan.id})
        self.env.transaction.clear()
        self._plan()
        with self.assertRaisesRegex(ValidationError, 'cannot overlap'):
            self._plan(start=self.d(10))
        self.env.transaction.clear()
        self._plan(period='weekly', start=self.d(5))  # a week inside a month
        self._plan(warehouse=self.wh_lahore)  # another branch
        self._plan(program=self.p_ration)  # another program

    def test_plan_cannot_end_in_the_past(self):
        with self.assertRaisesRegex(ValidationError, 'past'):
            self._plan(period='daily', start=self.d(-1))

    def test_close_cron(self):
        plan = self._plan(period='daily')
        self.env.cr.execute("UPDATE monthly_planning SET from_date = %s, to_date = %s WHERE id = %s",
                            (self.d(-2), self.d(-2), plan.id))
        plan.invalidate_recordset()
        self.env['monthly.planning']._cron_close_plans()
        self.assertEqual(plan.state, 'closed')

    def test_only_draft_location_plans_are_deleted(self):
        draft = self._plan()
        draft.with_user(self.planner).unlink()
        self.assertFalse(draft.exists())
        plan = self._plan()
        self._request(plan, 5)
        plan.with_user(self.planner).action_submit()
        with self.assertRaisesRegex(UserError, 'Draft'):
            plan.with_user(self.head).unlink()
        with self.assertRaises(UserError):
            plan.consolidated_id.with_user(self.head).unlink()

    def test_copy_to_next_period(self):
        self._demand(self.rice, 4, day=10)
        plan = self._plan(period='weekly', start=self.d(1))
        action = plan.with_user(self.planner).action_copy_next()
        nxt = self.env['monthly.planning'].browse(action['res_id'])
        self.assertEqual((nxt.from_date, nxt.to_date, nxt.program_id), (self.d(8), self.d(14), self.p_kitchen))
        self.assertEqual(self._line(nxt).committed_qty, 4, 'its forecast is filled')


@tagged('post_install', '-at_install')
class TestForecast(PlanningCase):

    def test_forecast_fills_the_lines(self):
        self._demand(self.rice, 10, day=3)                       # committed
        self._demand(self.rice, 4, day=5, status='tentative')    # pending approval
        self._demand(self.rice, 3, day=-5)                       # carried over, not given yet
        self._demand(self.rice, 99, day=-6, status='done')       # given: not counted
        self._demand(self.rice, 50, node=self.lahore)            # another branch
        self._demand(self.oil, 7, program=self.p_ration)         # another program
        self._stock(self.rice, self.wh_gulshan.lot_stock_id, 5)
        plan = self._plan()
        line = self._line(plan)
        self.assertEqual(plan.product_line_ids.product_id, self.rice)
        self.assertEqual((line.committed_qty, line.pending_qty, line.carried_qty, line.forecast_qty),
                         (10, 4, 3, 17))
        self.assertEqual((line.on_hand_qty, line.suggested_qty, line.requested_qty), (5, 12, 12),
                         'Suggested = Forecast − On Hand; Requested starts there')
        # the planner types Requested: a refresh keeps it
        line.with_user(self.planner).requested_qty = 20
        self._demand(self.rice, 6, day=4)
        self._demand(self.oil, 2, day=4)
        plan.with_user(self.planner).action_fill_forecast()
        self.assertEqual((line.committed_qty, line.requested_qty), (16, 20))
        oil = self._line(plan, self.oil)
        self.assertEqual((oil.committed_qty, oil.requested_qty), (2, 2), 'a new product of the forecast')
        # the planner adds a product outside the forecast
        extra = self._request(plan, 3, self.env['product.product'].create({'name': 'PL Sugar', 'type': 'product'}))
        self.assertTrue(extra.requested_edited)
        plan.with_user(self.planner).action_fill_forecast()
        self.assertTrue(extra.exists(), 'a product typed by the planner stays')

    def test_history_when_the_program_has_no_lines(self):
        for days, transferred in ((-70, 30), (-40, 20)):
            old = self._plan(program=self.p_ration, start=self.d(100 + days))
            line = self._request(old, transferred)
            self.env.flush_all()
            self.env.cr.execute("UPDATE monthly_planning SET from_date = %s, to_date = %s, state = 'approved' "
                                "WHERE id = %s", (self.d(days), self.d(days + 29), old.id))
            self.env.cr.execute('UPDATE monthly_planning_product SET transferred_qty = %s WHERE id = %s',
                                (transferred, line.id))
        self.env.invalidate_all()
        plan = self._plan(program=self.p_ration)
        line = self._line(plan)
        self.assertEqual((line.history_qty, line.from_history, line.requested_qty), (25, True, 25),
                         'the average of the last plans')

    def test_cash_lines_never_join_plans(self):
        welfare = self._welfare(self.d(3), amount=700)
        welfare.state = 'approve'
        line = self._line_of(welfare.welfare_line_ids)
        plan = self._plan(program=self.p_welfare)
        self.assertEqual(line.kind, 'cash')
        self.assertFalse(line.plan_id, 'cash is in the Cash Forecast only')
        self.assertFalse(plan.product_line_ids)
        self.assertEqual(line.cash_out, line.amount)

    def test_in_kind_welfare_goes_to_the_forecast(self):
        welfare = self._welfare(self.d(3), product=self.rice, qty=3, amount=0)
        welfare.welfare_line_ids.disbursement_category_id = self.env['disbursement.category'].create(
            {'name': 'PL In Kind'})
        welfare.state = 'approve'
        plan = self._plan(program=self.p_welfare)
        line = self._line_of(welfare.welfare_line_ids)
        self.assertEqual((line.kind, line.plan_id), ('goods', plan))
        self.assertEqual(self._line(plan).committed_qty, 3)

    def test_program_lines_cannot_be_typed(self):
        plan = self._plan()
        with self.assertRaisesRegex(UserError, 'Products tab'):
            self.env['planning.line'].with_user(self.planner).create({
                'plan_id': plan.id, 'program_id': self.p_kitchen.id, 'date': self.d(2),
                'product_id': self.rice.id, 'quantity': 1})


@tagged('post_install', '-at_install')
class TestConsolidation(PlanningCase):

    def test_the_example_1500_to_750(self):
        """3 locations ask 500 Pcs each; 1500 consolidated; the HOD makes it
        750: each location gets 250; then nobody changes it."""
        plans = self.env['monthly.planning']
        for warehouse in (self.wh_gulshan, self.wh_johar, self.wh_lahore):
            plan = self._plan(warehouse=warehouse)
            self._request(plan, 500)
            plans |= plan
        plans[0].with_user(self.planner).action_submit()
        cons = plans[0].consolidated_id
        self.assertEqual((cons.plan_kind, cons.state, cons.program_id, cons.source_location_id),
                         ('consolidated', 'submitted', self.p_kitchen, self.store))
        self.assertEqual(cons.waiting_plan_ids, plans[1:], 'the locations not confirmed yet')
        for plan in plans[1:]:
            plan.with_user(self.planner).action_submit()
        self.assertEqual(plans.consolidated_id, cons, 'one consolidated plan per program and period')
        self.assertFalse(cons.waiting_plan_ids)
        self.assertEqual(self._line(cons).requested_qty, 1500)
        # only the Manager approves, only the HOD changes the quantity
        with self.assertRaises(AccessError):
            cons.with_user(self.planner).action_approve()
        cons.with_user(self.head).action_approve()
        self.assertEqual((cons.state, self._line(cons).approved_qty), ('manager', 1500))
        with self.assertRaises(UserError):
            self._line(cons).with_user(self.head).approved_qty = 100
        with self.assertRaises(UserError):
            self._line(plans[0]).with_user(self.planner).requested_qty = 900
        # the form saves the line through the plan
        with self.assertRaises(UserError):
            plans[0].with_user(self.planner).write(
                {'product_line_ids': [(1, self._line(plans[0]).id, {'requested_qty': 900})]})
        cons.with_user(self.hod).write({'product_line_ids': [(1, self._line(cons).id, {'approved_qty': 750})]})
        with self.assertRaises(UserError):
            cons.with_user(self.hod).write({'period': 'daily'})
        cons.with_user(self.hod).action_hod_approve()
        self.assertEqual(cons.state, 'approved')
        self.assertEqual(set(plans.mapped('state')), {'approved'})
        self.assertEqual([self._line(p).approved_qty for p in plans], [250, 250, 250])
        # locked
        for user, line, vals in ((self.hod, self._line(cons), {'approved_qty': 900}),
                                 (self.planner, self._line(plans[0]), {'approved_qty': 300}),
                                 (self.planner, self._line(plans[0]), {'requested_qty': 300})):
            with self.assertRaises(UserError):
                line.with_user(user).write(vals)

    def test_uneven_share_and_hod_raises(self):
        cons, plans = self._approved([(self.wh_gulshan, 100), (self.wh_johar, 200), (self.wh_lahore, 33)], 100)
        self.assertEqual([self._line(p).approved_qty for p in plans], [30, 60, 10])
        self.assertEqual(sum(self._line(p).approved_qty for p in plans), 100)

    def test_hod_raises_the_quantity(self):
        cons, plans = self._approved([(self.wh_gulshan, 300), (self.wh_lahore, 600)], 1200)
        self.assertEqual([self._line(p).approved_qty for p in plans], [400, 800])

    def test_a_plan_joining_after_the_manager_goes_back_to_the_manager(self):
        first = self._plan()
        self._request(first, 10)
        first.with_user(self.planner).action_submit()
        cons = first.consolidated_id
        cons.with_user(self.head).action_approve()
        late = self._plan(warehouse=self.wh_lahore)
        self._request(late, 5)
        late.with_user(self.planner).action_submit()
        self.assertEqual((cons.state, self._line(cons).requested_qty), ('submitted', 15))
        cons.with_user(self.head).action_approve()
        cons.with_user(self.hod).action_hod_approve()
        third = self._plan(warehouse=self.wh_johar)
        self._request(third, 5)
        with self.assertRaisesRegex(UserError, 'HOD'):
            third.with_user(self.planner).action_submit()

    def test_confirm_needs_a_request(self):
        plan = self._plan()
        with self.assertRaisesRegex(UserError, 'requests nothing'):
            plan.with_user(self.planner).action_submit()

    def test_withdraw_and_send_back(self):
        a, b = self._plan(), self._plan(warehouse=self.wh_lahore)
        self._request(a, 10)
        self._request(b, 20)
        (a | b).with_user(self.planner).action_submit()
        cons = a.consolidated_id
        b.with_user(self.planner).action_withdraw()
        self.assertEqual((b.state, b.consolidated_id, self._line(cons).requested_qty), ('draft', cons.browse(), 10))
        b.with_user(self.planner).action_submit()
        cons.with_user(self.head).action_approve()
        wizard = self.env['planning.reset.wizard'].with_user(self.head).create(
            {'plan_ids': [(6, 0, cons.ids)], 'location_plan_ids': [(6, 0, a.ids)], 'reason': 'Too much'})
        wizard.action_confirm()
        self.assertEqual((a.state, b.state, cons.state), ('draft', 'submitted', 'submitted'))
        self.assertEqual(self._line(cons).requested_qty, 20)
        b.with_user(self.planner).action_withdraw()
        self.assertFalse(cons.exists(), 'empty: the consolidated plan goes')

    def test_back_to_the_hod_before_any_transfer(self):
        cons, plans = self._approved([(self.wh_gulshan, 10)], 8)
        cons.with_user(self.head)._reset_draft('Wrong figure')
        self.assertEqual((cons.state, plans.state, self._line(plans).approved_qty), ('manager', 'submitted', 0))
        self._line(cons).with_user(self.hod).approved_qty = 6
        cons.with_user(self.hod).action_hod_approve()
        self.assertEqual(self._line(plans).approved_qty, 6)


@tagged('post_install', '-at_install')
class TestTransfer(PlanningCase):

    def test_transfer_200_then_25(self):
        """Approved 250: 200 sent first, then 25 → 225; more than what is
        left is refused."""
        self._stock(self.rice, self.store, 1000)
        cons, plans = self._approved([(self.wh_gulshan, 500), (self.wh_johar, 500), (self.wh_lahore, 500)], 750)
        plan = plans[0]
        line = self._line(plan)
        self.assertEqual(line.remaining_qty, 250)
        plan.with_user(self.planner).write({'product_line_ids': [(1, line.id, {'transfer_qty': 200})]})
        plan.with_user(self.planner).action_transfer()
        self.assertEqual((line.transferred_qty, line.remaining_qty, line.transfer_qty), (200, 50, 0))
        picking = line.move_ids.picking_id
        self.assertEqual((picking.location_id, picking.location_dest_id), (self.store, self.wh_gulshan.lot_stock_id))
        line.with_user(self.planner).transfer_qty = 25
        plan.with_user(self.planner).action_transfer()
        self.assertEqual((line.transferred_qty, line.remaining_qty), (225, 25))
        self.assertEqual(len(line.move_ids.picking_id), 2)
        with self.assertRaisesRegex(ValidationError, 'at most 25'):
            line.with_user(self.planner).transfer_qty = 30
        # received once validated
        self.assertEqual(line.received_qty, 0)
        picking.move_ids.quantity = 200
        picking.move_ids.picked = True
        picking.with_user(self.planner).sudo().button_validate()
        self.assertEqual(line.received_qty, 200)
        # the rest: the plan is done; the consolidated plan when every location is
        line.with_user(self.planner).transfer_qty = 25
        plan.with_user(self.planner).action_transfer()
        self.assertEqual((line.remaining_qty, plan.state, cons.state), (0, 'done', 'approved'))
        for other in plans[1:]:
            self._line(other).with_user(self.planner).transfer_qty = 250
            other.with_user(self.planner).action_transfer()
        self.assertEqual(cons.state, 'done')
        # no going back once transferred
        with self.assertRaises(UserError):
            self._line(plans[1]).with_user(self.planner).transfer_qty = 1

    def test_cancelled_transfer_frees_the_quantity(self):
        self._stock(self.rice, self.store, 100)
        cons, plans = self._approved([(self.wh_gulshan, 50)])
        line = self._line(plans)
        line.with_user(self.planner).transfer_qty = 50
        plans.with_user(self.planner).action_transfer()
        self.assertEqual(plans.state, 'done')
        line.move_ids.picking_id.action_cancel()
        self.assertEqual((line.transferred_qty, plans.state), (0, 'approved'))

    def test_transfer_only_when_approved(self):
        plan = self._plan()
        self._request(plan, 10)
        with self.assertRaises(UserError):
            self._line(plan).with_user(self.planner).transfer_qty = 5
        with self.assertRaises(UserError):
            plan.with_user(self.planner).action_transfer()

    def test_shortfall_to_purchase_requisition(self):
        self._stock(self.rice, self.store, 100)
        cons, plans = self._approved([(self.wh_gulshan, 300), (self.wh_lahore, 100)])
        action = cons.with_user(self.buyer).action_shortfall()
        wizard = self.env['monthly.planning.pr.wizard'].with_user(self.buyer).with_context(
            action['context']).create({})
        rice = wizard.line_ids.filtered(lambda l: l.product_id == self.rice)
        self.assertEqual((rice.demand_qty, rice.on_hand_qty, rice.order_qty), (400, 100, 300))
        wizard.action_confirm()
        self.assertTrue(self._line(cons).purchase_requisition_ids)


@tagged('post_install', '-at_install')
class TestOutputs(PlanningCase):

    def test_cash_forecast_totals(self):
        for day in (2, 9, 40):
            self._welfare(self.d(day), amount=100 * day).state = 'approve'
        self._welfare(self.d(3), amount=5000).state = 'completed'
        Line = self.env['planning.line']
        domain = [('kind', '=', 'cash'), ('program_id', '=', self.p_welfare.id), ('status', '!=', 'tentative'),
                  ('source_model', '=', 'welfare.line')]
        lines = Line.search(domain)
        self.assertEqual(sum(lines.mapped('cash_out')), sum(l.amount for l in lines))
        for interval in ('day', 'week', 'month'):
            groups = Line.read_group(domain, ['cash_out:sum'], ['date:%s' % interval])
            self.assertAlmostEqual(sum(g['cash_out'] for g in groups), sum(lines.mapped('cash_out')))

    def test_excel_import(self):
        import openpyxl
        plan = self._plan(period='weekly')
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = 'Kitchen Planning'
        sheet.append(['Date', 'Product', 'Quantity'])
        sheet.append([self.d(2), 'PL Rice', 7])
        sheet.append([self.d(3), 'PL Rice', 2])
        sheet.append([self.d(2), 'No Such Product', 1])
        other = book.create_sheet('Ration')  # not this plan's program
        other.append(['Date', 'Product', 'Quantity'])
        other.append([self.d(2), 'PL Oil', 3])
        data = io.BytesIO()
        book.save(data)
        wizard = self.env['import.monthly.planning.wizard'].with_user(self.planner).create({
            'monthly_planning_id': plan.id, 'file_data': base64.b64encode(data.getvalue())})
        wizard.action_import()
        self.assertEqual(self._line(plan).requested_qty, 9)
        self.assertFalse(self._line(plan, self.oil))


@tagged('post_install', '-at_install')
class TestAccess(PlanningCase):

    def test_branch_user_sees_own_plans_and_every_consolidated_plan(self):
        ours, theirs = self._plan(), self._plan(warehouse=self.wh_lahore)
        self._request(ours, 1)
        self._request(theirs, 1)
        (ours | theirs).with_user(self.planner).action_submit()
        Plan = self.env['monthly.planning'].with_user(self.branch_planner)
        self.assertEqual(Plan.search([('plan_kind', '=', 'location'), ('id', 'in', (ours | theirs).ids)]), ours)
        self.assertEqual(Plan.search([('plan_kind', '=', 'consolidated'), ('program_id', '=', self.p_kitchen.id)]),
                         ours.consolidated_id)
        lines = self.env['monthly.planning.product'].with_user(self.branch_planner).search(
            [('plan_id', 'in', (ours | theirs).ids)])
        self.assertEqual(lines.plan_id, ours)

    def test_auditor_reads_only(self):
        plan = self._plan()
        line = self._request(plan, 2)
        self.assertEqual(self.env['monthly.planning'].with_user(self.auditor).browse(plan.id).name, plan.name)
        self.assertEqual(line.with_user(self.auditor).requested_qty, 2)
        with self.assertRaises(AccessError):
            line.with_user(self.auditor).write({'requested_qty': 1})
        with self.assertRaises(AccessError):
            self._plan(start=self.d(40), user=self.auditor)

    def test_only_the_hod_gives_the_final_approval(self):
        plan = self._plan()
        self._request(plan, 2)
        plan.with_user(self.planner).action_submit()
        cons = plan.consolidated_id
        cons.with_user(self.head).action_approve()
        with self.assertRaises(AccessError):
            cons.with_user(self.head).action_hod_approve()
        with self.assertRaises(UserError):
            plan.with_user(self.hod).action_hod_approve()  # a location plan
        cons.with_user(self.hod).action_hod_approve()
        self.assertEqual(cons.approved_by_id, self.hod)
        self.assertTrue(self.env.ref('bn_planning.group_planning_hod') in
                        self.env.ref('bn_planning.group_planning_admin').implied_ids)


@tagged('post_install', '-at_install')
class TestSources(PlanningCase):

    def test_welfare_one_time(self):
        self._plan(program=self.p_welfare)
        welfare = self._welfare(self.d(3), amount=700)
        wline = welfare.welfare_line_ids
        self.assertFalse(self._line_of(wline), 'a draft application is not planned')
        welfare.state = 'completed'
        line = self._line_of(wline)
        self.assertEqual((line.status, line.program_id, line.node_id, line.plan_id), ('tentative', self.p_welfare,
                                                                                       self.gulshan, line.plan_id.browse()))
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
class TestSchedules(PlanningCase):
    """Plan Schedules create the daily, weekly and monthly plans, and the
    program lines (Welfare, Microfinance) land in them."""

    def _schedule(self, period, locations=None, programs=None, **vals):
        locations = locations or self.wh_gulshan.lot_stock_id
        vals = dict({'period': period, 'location_ids': [(6, 0, locations.ids)]}, **vals)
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

    def test_weekly_schedule_creates_plans_once_per_location(self):
        schedule = self._schedule('weekly', (self.wh_gulshan | self.wh_lahore).lot_stock_id, self.p_welfare,
                                  weekday=str(self.today.weekday()))
        schedule.with_user(self.head).action_create_plans()
        plans = schedule.plan_ids
        self.assertEqual(len(plans), 4, '2 weeks x 2 locations')
        self.assertEqual(plans.node_id, self.gulshan | self.lahore, "each plan has its location's Branch / Site")
        self.assertEqual(plans.location_dest_id, (self.wh_gulshan | self.wh_lahore).lot_stock_id)
        self.assertEqual(set(plans.mapped('period')), {'weekly'})
        self.assertEqual(set(plans.mapped('state')), {'draft'})
        self.assertEqual(sorted(set(plans.mapped('from_date'))), [self.today, self.d(7)])
        self.assertEqual(plans.program_id, self.p_welfare)
        self.assertEqual(set(plans.mapped('plan_kind')), {'location'})
        self.assertEqual(schedule.plan_count, 4)
        # run again (the nightly job): nothing new
        self.assertFalse(self.env['planning.schedule']._cron_create_plans())
        self.assertEqual(len(schedule.plan_ids), 4)
        self.assertIn('0 plan(s) created', schedule.last_result)
        self.assertFalse(schedule.message_ids.tracking_value_ids.filtered(
            lambda t: t.field_id.name in ('last_run', 'last_result')), 'the run log stays out of the chatter')

    def test_welfare_and_microfinance_lines_land_in_scheduled_plans(self):
        welfare = self._welfare(self.d(3), product=self.rice, qty=2)
        welfare.welfare_line_ids.disbursement_category_id = self.env['disbursement.category'].create(
            {'name': 'PS In Kind'})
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
        existing = self._plan(self.p_welfare, period='weekly', start=self.today)
        schedule = self._schedule('weekly', programs=self.p_welfare, weekday=str(self.today.weekday()))
        new = schedule._create_plans()
        self.assertEqual(new.mapped('from_date'), [self.d(7)], 'the week already planned is left alone')
        self.assertIn(existing.display_name, schedule.last_result)
        # another program does not clash
        other = self._schedule('weekly', programs=self.p_kitchen, weekday=str(self.today.weekday()))
        self.assertEqual(len(other._create_plans()), 2)

    def test_location_without_branch_and_paused(self):
        bare = self.env['stock.location'].create({'name': 'PS Bare', 'usage': 'internal'})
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
                {'period': 'daily', 'location_ids': [(6, 0, self.wh_gulshan.lot_stock_id.ids)]})

    def test_program_setup_helpers(self):
        self.assertIn('Automatic', self.p_welfare.how_it_works)
        self.assertIn('Manual', self.p_ration.how_it_works)
        action = self.p_kitchen.with_user(self.head).action_new_schedule()
        self.assertEqual(action['context']['default_period'], 'daily')
        schedule = self.env['planning.schedule'].with_user(self.head).with_context(action['context']).create(
            {'location_ids': [(6, 0, self.wh_gulshan.lot_stock_id.ids)]})
        self.assertEqual((schedule.period, schedule.program_ids, schedule.periods_ahead),
                         ('daily', self.p_kitchen, 7))
        self.assertEqual(self.p_kitchen.schedule_count, 1)


@tagged('post_install', '-at_install')
class TestPlanByLocation(PlanningCase):
    """A location plan is made for the Location chosen on it: its Branch /
    Site and warehouse are read-only and follow that location."""

    def test_branch_and_warehouse_follow_the_location(self):
        Plan = self.env['monthly.planning']
        self.assertTrue(Plan._fields['node_id'].readonly and Plan._fields['warehouse_id'].readonly)
        shelf = self.env['stock.location'].create(
            {'name': 'PLB Shelf', 'usage': 'internal', 'location_id': self.wh_johar.lot_stock_id.id})
        plan = self._plan(location_dest_id=shelf.id)
        self.assertEqual((plan.location_dest_id, plan.node_id, plan.warehouse_id), (shelf, self.johar, self.wh_johar))
        self.assertIn(self.johar.name, plan.name)
        self.assertEqual(plan._stock_location(), shelf, 'on hand is read at the chosen location')

    def test_changing_the_location_moves_the_branch_and_its_lines(self):
        gulshan_line = self._demand(self.rice, 4)
        johar_line = self._demand(self.rice, 6, node=self.johar)
        plan = self._plan()
        self.assertEqual((plan.node_id, gulshan_line.plan_id), (self.gulshan, plan))
        plan.with_user(self.planner).location_dest_id = self.wh_johar.lot_stock_id
        self.assertEqual((plan.node_id, plan.warehouse_id), (self.johar, self.wh_johar))
        self.assertFalse(gulshan_line.plan_id, "Gulshan's line leaves the plan")
        self.assertEqual(johar_line.plan_id, plan, "Johar's line joins it")

    def test_location_outside_a_warehouse_uses_its_tag(self):
        tagged = self.env['stock.location'].create(
            {'name': 'PLB Tagged', 'usage': 'internal', 'analytic_account_id': self.lahore.id})
        plan = self._plan(location_dest_id=tagged.id)
        self.assertEqual((plan.node_id, plan.warehouse_id.id), (self.lahore, False))

    def test_a_location_is_required_and_must_have_a_branch(self):
        Plan = self.env['monthly.planning'].with_user(self.planner)
        with self.assertRaisesRegex(ValidationError, 'Location'):
            Plan.create({'program_id': self.p_kitchen.id, 'period': 'monthly', 'from_date': self.d(1)})
        self.env.transaction.clear()
        bare = self.env['stock.location'].create({'name': 'PLB Bare', 'usage': 'internal'})
        with self.assertRaisesRegex(ValidationError, 'no Branch / Site'):
            self._plan(location_dest_id=bare.id)

    def test_one_plan_per_branch_whatever_the_location(self):
        self._plan()
        shelf = self.env['stock.location'].create(
            {'name': 'PLB Shelf 2', 'usage': 'internal', 'location_id': self.wh_gulshan.lot_stock_id.id})
        with self.assertRaisesRegex(ValidationError, 'cannot overlap'):
            self._plan(location_dest_id=shelf.id)

    def test_copy_next_keeps_the_location(self):
        shelf = self.env['stock.location'].create(
            {'name': 'PLB Shelf 3', 'usage': 'internal', 'location_id': self.wh_gulshan.lot_stock_id.id})
        plan = self._plan(period='weekly', location_dest_id=shelf.id)
        nxt = self.env['monthly.planning'].browse(plan.with_user(self.planner).action_copy_next()['res_id'])
        self.assertEqual((nxt.location_dest_id, nxt.node_id), (shelf, self.gulshan))

    def test_migration_moves_schedule_warehouses_to_locations(self):
        import importlib.util
        from odoo.modules.module import get_module_path
        schedule = self.env['planning.schedule'].with_user(self.head).create(
            {'period': 'daily', 'location_ids': [(6, 0, self.wh_lahore.lot_stock_id.ids)]})
        cr = self.env.cr
        cr.execute('CREATE TABLE planning_schedule_warehouse_rel (schedule_id int, warehouse_id int)')
        cr.execute('INSERT INTO planning_schedule_warehouse_rel VALUES (%s, %s), (%s, %s)',
                   (schedule.id, self.wh_gulshan.id, schedule.id, self.wh_johar.id))
        path = get_module_path('bn_planning') + '/migrations/17.0.3.3.0/post-migrate.py'
        spec = importlib.util.spec_from_file_location('bn_planning_lb_migrate', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(cr, '17.0.3.2.0')
        schedule.invalidate_recordset(['location_ids'])
        self.assertEqual(schedule.location_ids,
                         (self.wh_lahore | self.wh_gulshan | self.wh_johar).lot_stock_id)
        cr.execute("SELECT to_regclass('planning_schedule_warehouse_rel')")
        self.assertIsNone(cr.fetchone()[0], 'the old table is dropped')


@tagged('post_install', '-at_install')
class TestDashboard(PlanningCase):
    """The Planning Dashboard screen's figures (planning.dashboard)."""

    def _data(self, user=None, **filters):
        filters = dict({'date_from': fields.Date.to_string(self.d(-40)),
                        'date_to': fields.Date.to_string(self.d(40))}, **filters)
        return self.env['planning.dashboard'].with_user(user or self.head).get_dashboard_data(filters)

    @staticmethod
    def _card(data, key):
        cards = data['cards']['plans'] + data['cards']['lines'] + data['cards']['money']
        return next(card for card in cards if card['key'] == key)

    def test_steps_and_drill_down(self):
        draft = self._plan()
        self._request(draft, 3)
        submitted = self._plan(warehouse=self.wh_lahore)
        self._request(submitted, 4)
        submitted.with_user(self.planner).action_submit()
        data = self._data()
        Plan = self.env['monthly.planning'].with_user(self.head)
        for key, plan in (('draft', draft), ('manager', submitted.consolidated_id)):
            card = self._card(data, key)
            self.assertGreaterEqual(card['count'], 1)
            self.assertIn(plan, Plan.search(card['domain']))
            self.assertEqual(card['count'], Plan.search_count(card['domain']))
        self.assertNotIn(draft, Plan.search(self._card(data, 'manager')['domain']))
        recent = {row['id'] for row in data['recent_plans']}
        self.assertTrue({draft.id, submitted.id, submitted.consolidated_id.id} <= recent)
        # dates outside the plans: nothing
        empty = self._data(date_from=fields.Date.to_string(self.d(200)),
                           date_to=fields.Date.to_string(self.d(230)))
        self.assertEqual(self._card(empty, 'draft')['count'], 0)
        self.assertFalse(empty['recent_plans'])

    def test_values_per_program_and_location(self):
        """Approved 750 of 1500 (rice at 100): 250 each; 200 transferred to
        Gulshan shows in the program chart, the transfer chart once done and
        the still-to-transfer table."""
        self._stock(self.rice, self.store, 1000)
        cons, plans = self._approved([(self.wh_gulshan, 500), (self.wh_johar, 500), (self.wh_lahore, 500)], 750)
        gulshan = plans.filtered(lambda p: p.node_id == self.gulshan)
        self._line(gulshan).with_user(self.planner).transfer_qty = 200
        gulshan.with_user(self.planner).action_transfer()
        picking = self._line(gulshan).move_ids.picking_id
        picking.move_ids.quantity = 200
        picking.move_ids.picked = True
        picking.sudo().button_validate()

        data = self._data(program_id=self.p_kitchen.id)
        by_program = data['by_program']
        i = by_program['labels'].index(self.p_kitchen.name)
        self.assertEqual((by_program['requested'][i], by_program['approved'][i], by_program['transferred'][i]),
                         (150000, 75000, 20000))
        self.assertEqual(sum(data['transfers']['values']), 20000)
        rows = {row['node_id']: row for row in data['top_locations']}
        self.assertEqual((rows[self.gulshan.id]['remaining'], rows[self.gulshan.id]['progress']), (5000, 80.0))
        self.assertEqual(rows[self.johar.id]['remaining'], 25000)
        self.assertEqual(rows[self.gulshan.id]['plan_ids'], gulshan.ids)
        self.assertEqual(self._card(data, 'transfer')['count'], 3)
        states = {s['state']: s['count'] for s in data['by_state']}
        self.assertEqual(states.get('approved'), 3)

        # filtered on Karachi: Gulshan and Johar, not Lahore; the consolidated plan follows its locations
        karachi = self._data(program_id=self.p_kitchen.id, province_id=self.karachi.id)
        self.assertEqual({row['node_id'] for row in karachi['top_locations']}, {self.gulshan.id, self.johar.id})
        self.assertIn(cons.id, {row['id'] for row in karachi['recent_plans']})
        lahore = self._data(program_id=self.p_kitchen.id, branch_id=self.lahore.id, plan_kind='location')
        self.assertEqual({row['id'] for row in lahore['recent_plans']}, set(plans.filtered(
            lambda p: p.node_id == self.lahore).ids))

    def test_branch_user_sees_own_branch(self):
        self._plan()
        self._plan(warehouse=self.wh_lahore, user=self.planner)
        data = self._data(user=self.branch_planner)
        nodes = {self.env['monthly.planning'].browse(row['id']).node_id for row in data['recent_plans']}
        self.assertEqual(nodes, {self.gulshan})
        options = self.env['planning.dashboard'].with_user(self.branch_planner).get_filter_options()
        ids = {o['id'] for o in options['provinces'] + options['cities'] + options['branches']}
        self.assertIn(self.gulshan.id, ids)
        # their own top node stays a Province (it is not the only top node of the tree)
        self.assertIn(self.karachi.id, {o['id'] for o in options['provinces']})
        self.assertNotIn(self.lahore.id, ids)
        self.assertNotIn(self.johar.id, ids)

    def test_lines_and_cash(self):
        self._demand(self.rice, 5, day=-2)
        self._demand(self.rice, 5, day=3)
        self._demand(self.rice, 5, day=4, status='tentative')
        self._welfare(self.d(5), amount=700).state = 'approve'
        data = self._data(date_from=fields.Date.to_string(self.d(-30)), date_to=fields.Date.to_string(self.d(30)))
        for key in ('overdue', 'next7', 'tentative'):
            self.assertGreaterEqual(self._card(data, key)['count'], 1, key)
        Line = self.env['planning.line'].with_user(self.head)
        overdue = Line.search(self._card(data, 'overdue')['domain'])
        self.assertTrue(overdue and all(line.date < self.today for line in overdue))
        cash = Line.search(self._card(data, 'cash_out')['domain'])
        self.assertAlmostEqual(self._card(data, 'cash_out')['amount'], sum(cash.mapped('cash_out')))
        self.assertGreaterEqual(self._card(data, 'cash_out')['amount'], 700)
        self.assertAlmostEqual(sum(data['cash']['cash_out']), self._card(data, 'cash_out')['amount'])
        self.assertAlmostEqual(self._card(data, 'net')['amount'],
                               self._card(data, 'cash_in')['amount'] - self._card(data, 'cash_out')['amount'])
        # the chart steps per day up to two months, per month beyond
        self.assertEqual(len(data['cash']['labels']), 61)
        year = self._data(date_from=fields.Date.to_string(self.today.replace(month=1, day=1)),
                          date_to=fields.Date.to_string(self.today.replace(month=12, day=31)))
        self.assertEqual(len(year['cash']['labels']), 12)


@tagged('post_install', '-at_install')
class TestPlanningModes(PlanningCase):
    """Planning Setup: Automatic / Manual / Both, and the periods a program is
    planned on."""

    def _history_plan(self, program, product, transferred, days):
        """An approved plan of Gulshan ``days`` from today that transferred
        ``transferred`` of ``product``."""
        old = self.env['monthly.planning'].with_context(planning_no_forecast=True).with_user(self.planner).create({
            'program_id': program.id, 'period': 'monthly', 'from_date': self.d(200 + days),
            'warehouse_id': self.wh_gulshan.id})
        line = self.env['monthly.planning.product'].sudo().create(
            {'plan_id': old.id, 'product_id': product.id, 'requested_qty': transferred})
        self.env.flush_all()
        self.env.cr.execute("UPDATE monthly_planning SET from_date = %s, to_date = %s, state = 'approved' "
                            "WHERE id = %s", (self.d(days), self.d(days + 29), old.id))
        self.env.cr.execute('UPDATE monthly_planning_product SET transferred_qty = %s WHERE id = %s',
                            (transferred, line.id))
        self.env.invalidate_all()
        return old

    def _setup(self, program, **vals):
        program.with_user(self.head).sudo().write(vals)

    def test_automatic_program_records_only(self):
        """Welfare (Automatic): the products of its records only, no history;
        planners change quantities but add no product and import nothing."""
        self._history_plan(self.p_welfare, self.oil, 40, -40)
        self._demand(self.rice, 6, program=self.p_welfare, day=3)
        plan = self._plan(program=self.p_welfare)
        self.assertEqual(plan.planning_mode, 'auto')
        self.assertEqual(plan.product_line_ids.product_id, self.rice, 'no history product')
        self._line(plan).with_user(self.planner).requested_qty = 8
        self.assertEqual(self._line(plan).requested_qty, 8)
        with self.assertRaisesRegex(UserError, 'planned automatically'):
            self.env['monthly.planning.product'].with_user(self.planner).create(
                {'plan_id': plan.id, 'product_id': self.oil.id, 'requested_qty': 1})
        with self.assertRaisesRegex(ValidationError, 'planned automatically'):
            self.env['import.monthly.planning.wizard'].with_user(self.planner).create({
                'monthly_planning_id': plan.id, 'file_data': b'eA=='}).action_import()

    def test_manual_program_ignores_its_records(self):
        self._setup(self.p_welfare, planning_mode='manual')
        self._history_plan(self.p_welfare, self.oil, 40, -70)
        self._history_plan(self.p_welfare, self.oil, 20, -40)
        self._demand(self.rice, 6, program=self.p_welfare, day=3)
        plan = self._plan(program=self.p_welfare)
        self.assertEqual(plan.planning_mode, 'manual')
        self.assertEqual(plan.product_line_ids.product_id, self.oil, 'the last plans, not the records')
        self.assertEqual((self._line(plan, self.oil).history_qty, self._line(plan, self.oil).requested_qty),
                         (30, 30))
        added = self._request(plan, 2, self.rice)
        self.assertTrue(added.requested_edited, 'planners add products')

    def test_both_records_then_history(self):
        """Both: rice from the records (its history is not added), oil from the
        last plans."""
        self._setup(self.p_welfare, planning_mode='both')
        old = self._history_plan(self.p_welfare, self.oil, 40, -40)
        self.env['monthly.planning.product'].sudo().create(
            {'plan_id': old.id, 'product_id': self.rice.id, 'requested_qty': 90})
        self.env.flush_all()
        self.env.cr.execute("UPDATE monthly_planning_product SET transferred_qty = 90 WHERE plan_id = %s "
                            "AND product_id = %s", (old.id, self.rice.id))
        self.env.invalidate_all()
        self._demand(self.rice, 6, program=self.p_welfare, day=3)
        plan = self._plan(program=self.p_welfare)
        rice, oil = self._line(plan, self.rice), self._line(plan, self.oil)
        self.assertEqual((rice.committed_qty, rice.history_qty, rice.forecast_qty), (6, 0, 6))
        self.assertEqual((oil.committed_qty, oil.history_qty, oil.forecast_qty), (0, 40, 40))
        self._request(plan, 1, self.env['product.product'].create({'name': 'PL Salt', 'type': 'product'}))

    def test_mode_change_applies_on_refresh_of_draft_plans(self):
        self._history_plan(self.p_welfare, self.oil, 40, -40)
        self._demand(self.rice, 6, program=self.p_welfare, day=3)
        draft = self._plan(program=self.p_welfare)
        confirmed = self._plan(program=self.p_welfare, warehouse=self.wh_lahore)
        self._demand(self.rice, 2, program=self.p_welfare, node=self.lahore, day=3)
        confirmed.with_user(self.planner).action_fill_forecast()
        confirmed.with_user(self.planner).action_submit()
        self._setup(self.p_welfare, planning_mode='both')
        self.assertEqual(draft.planning_mode, 'auto', 'nothing changes until refreshed')
        draft.with_user(self.planner).action_fill_forecast()
        self.assertEqual(draft.planning_mode, 'both')
        self.assertEqual(set(draft.product_line_ids.product_id.ids), {self.rice.id, self.oil.id})
        self.assertEqual(confirmed.planning_mode, 'auto', 'a confirmed plan keeps its mode')

    def test_setup_rules(self):
        self.assertEqual(self.p_ration.planning_mode, 'manual', 'no records: Manual')
        self.assertEqual(self.p_welfare.planning_mode, 'auto', 'records: Automatic by default')
        with self.assertRaisesRegex(ValidationError, 'no program records'):
            self.p_ration.planning_mode = 'both'
        self.p_ration.planning_mode = 'manual'  # the refused value stays in the test's cache
        with self.assertRaisesRegex(ValidationError, 'at least one period'):
            self.p_ration.write({'allow_daily': False, 'allow_weekly': False, 'allow_monthly': False})
        self.p_ration.write({'allow_daily': True, 'allow_weekly': True, 'allow_monthly': True})
        with self.assertRaisesRegex(ValidationError, 'usual period'):
            self.p_ration.write({'default_period': 'monthly', 'allow_monthly': False})
        self.p_ration.write({'allow_monthly': True})
        self.p_ration.write({'allow_daily': False, 'allow_monthly': False, 'default_period': 'weekly'})
        self.assertEqual(self.p_ration._allowed_periods(), ['weekly'])
        self.assertIn('Planned Weekly', self.p_ration.how_it_works)
        self.assertIn('Manual', self.p_ration.how_it_works)
        self.p_welfare.planning_mode = 'both'
        self.assertIn('Both', self.p_welfare.how_it_works)

    def test_periods_on_plans_and_schedules(self):
        self.p_ration.write({'allow_daily': False, 'allow_monthly': False, 'default_period': 'weekly'})
        with self.assertRaisesRegex(ValidationError, 'planned Weekly only'):
            self._plan(program=self.p_ration, period='monthly')
        weekly = self._plan(program=self.p_ration, period='weekly')
        self.assertEqual(weekly.period, 'weekly')
        Schedule = self.env['planning.schedule'].with_user(self.head)
        with self.assertRaisesRegex(ValidationError, 'cannot be planned monthly'):
            Schedule.create({'period': 'monthly', 'location_ids': [(6, 0, self.wh_johar.lot_stock_id.ids)],
                             'program_ids': [(6, 0, self.p_ration.ids)]})
        every = Schedule.create({'period': 'monthly', 'location_ids': [(6, 0, self.wh_johar.lot_stock_id.ids)]})
        self.assertNotIn(self.p_ration, every._programs(), 'programs not planned monthly are skipped')
        self.assertIn(self.p_welfare, every._programs())
        # a plan confirmed before the change keeps its period
        self.p_kitchen.write({'allow_monthly': True})
        plan = self._plan()
        self._request(plan, 3)
        plan.with_user(self.planner).action_submit()
        self.p_kitchen.write({'allow_monthly': False, 'default_period': 'weekly'})
        self.assertEqual(plan.period, 'monthly')

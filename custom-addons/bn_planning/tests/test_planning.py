import base64
import importlib.util
import io
from datetime import date, datetime, timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.modules.module import get_module_path
from odoo.tests import Form, tagged

from odoo.addons.bn_stock_location.tests.test_node_access import NodeFixture

from ..models.monthly_planning import period_end
from ..models.planning_product import share_out


def _migration(version, step='post'):
    path = get_module_path('bn_planning') + '/migrations/%s/%s-migrate.py' % (version, step)
    spec = importlib.util.spec_from_file_location('bn_planning_%s_%s' % (version.replace('.', '_'), step), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install')
class PlanningCase(NodeFixture):
    """Location plans of Gulshan, Johar and Lahore, a central store they are
    supplied from, planners, a Manager and an HOD."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        ref = env.ref
        cls.today = fields.Date.context_today(env['monthly.planning'])
        cls.d = staticmethod(lambda days: cls.today + timedelta(days=days))

        def user(login, *groups, **vals):
            ids = [ref('base.group_user').id, ref('stock.group_stock_user').id, ref('bn_planning.group_planning_root').id]
            ids += [ref('bn_planning.%s' % g).id for g in groups]
            return env['res.users'].with_context(no_reset_password=True).create(dict({
                'name': login, 'login': login, 'email': '%s@example.com' % login,
                'groups_id': [(6, 0, ids)], 'all_nodes': True,
                'allowed_product_category_ids': [(6, 0, env['product.category'].search([]).ids)]}, **vals))
        cls.planner = user('pl_user', 'group_planning_user')
        cls.buyer = user('pl_buyer', 'group_planning_user')
        cls.buyer.groups_id = [(4, ref('purchase.group_purchase_user').id)]
        cls.head = user('pl_head', 'group_planning_manager')
        cls.hod = user('pl_hod', 'group_planning_hod')
        cls.auditor = user('pl_audit', 'group_planning_audit')
        cls.branch_planner = user('pl_branch', 'group_planning_user', all_nodes=False,
                                  allowed_node_ids=[(6, 0, cls.gulshan.ids)])

        Product = env['product.product']
        cls.rice = Product.create({'name': 'PL Rice', 'type': 'product', 'standard_price': 100})
        cls.oil = Product.create({'name': 'PL Oil', 'type': 'product', 'standard_price': 50})
        cls.flour = Product.create({'name': 'PL Flour', 'type': 'product', 'standard_price': 10,
                                    'uom_id': ref('uom.product_uom_kgm').id,
                                    'uom_po_id': ref('uom.product_uom_kgm').id})
        cls.customers = ref('stock.stock_location_customers')

        # a program without operation types: what goes to customers / production counts
        cls.general = env['planning.program'].create({'name': 'PL General'})
        cls.central = env['stock.warehouse'].create({'name': 'PL Central Store', 'code': 'PLC'})
        cls.store = cls.central.lot_stock_id
        cls.plan_setup = env['planning.setup']._for_company()
        cls.plan_setup.write({'trend_periods': 3, 'trend_adjust': 0.0, 'cover_periods': 1})

    # ── helpers ────────────────────────────────────────────────────────────
    def _plan(self, warehouse=None, period='monthly', start=None, user=None, **vals):
        return self.env['monthly.planning'].with_user(user or self.planner).create(dict({
            'period': period, 'from_date': start or self.d(1), 'program_id': self.general.id,
            'location_dest_id': (warehouse or self.wh_gulshan).lot_stock_id.id}, **vals))

    def _stock(self, product, location, qty):
        self.env['stock.quant']._update_available_quantity(product, location, qty)

    def _move(self, product, source, dest, qty, days_ago, **vals):
        """A done move ``days_ago`` days back."""
        move = self.env['stock.move'].create(dict({
            'name': product.name, 'product_id': product.id, 'product_uom_qty': qty, 'product_uom': product.uom_id.id,
            'location_id': source.id, 'location_dest_id': dest.id}, **vals))
        move._action_confirm()
        move.quantity = qty
        move.picked = True
        move._action_done()
        when = datetime.combine(self.d(-days_ago), datetime.min.time()) + timedelta(hours=10)
        # write what is pending first: a later flush of the done date would undo the back-dating
        self.env.flush_all()
        self.env.cr.execute('UPDATE stock_move SET date = %s WHERE id = %s', (when, move.id))
        move.invalidate_recordset(['date'])
        return move

    def _use(self, product, qty, days_ago, warehouse=None):
        """``qty`` given out from the location ``days_ago`` days back."""
        location = (warehouse or self.wh_gulshan).lot_stock_id
        self._stock(product, location, qty)
        return self._move(product, location, self.customers, qty, days_ago)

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

    def _consolidated(self, plans):
        """The Manager consolidates the location plans' own consolidated plans
        (one each) into one."""
        cons = plans.consolidated_id
        if len(cons) > 1:
            cons.with_user(self.head).action_consolidate()
            cons = plans.consolidated_id
        return cons

    def _approve(self, cons):
        cons.with_user(self.head).action_approve()

    def _approved(self, quantities, hod_qty=None, product=None, start=None):
        """Location plans (warehouse → requested) confirmed, consolidated,
        approved by the Manager, then by the HOD (hod_qty: the HOD's figure).
        Returns (consolidated, plans)."""
        plans = self.env['monthly.planning']
        for warehouse, qty in quantities:
            plan = self._plan(warehouse=warehouse, start=start)
            self._request(plan, qty, product)
            plan.with_user(self.planner).action_submit()
            plans |= plan
        cons = self._consolidated(plans)
        self._approve(cons)
        if hod_qty is not None:
            self._line(cons, product).with_user(self.hod).approved_qty = hod_qty
        cons.with_user(self.hod).action_hod_approve()
        return cons, plans


@tagged('post_install', '-at_install')
class TestShareOut(PlanningCase):

    def test_share_out(self):
        self.assertEqual(share_out(750, [500, 500, 500], 1), [250, 250, 250], 'the example: 1500 → 750')
        self.assertEqual(share_out(100, [1, 1, 1], 1), [34, 33, 33], 'the step left goes to the first')
        self.assertEqual(share_out(10, [1, 2, 3], 1), [2, 3, 5], 'largest remainders; adds up exactly')
        self.assertEqual(sum(share_out(997, [123, 456, 789], 1)), 997)
        self.assertEqual(share_out(9, [0, 0, 0], 1), [3, 3, 3], 'no weight: equal')
        self.assertEqual(share_out(1, [0.5, 0.5], 0.01), [0.5, 0.5], 'kg in steps of 0.01')
        self.assertEqual(share_out(5, [], 1), [])


@tagged('post_install', '-at_install')
class TestTrend(PlanningCase):
    """Lines fill themselves from what the location used in its last periods."""

    def test_average_of_the_last_three_months(self):
        self._use(self.rice, 30, 5)
        self._use(self.rice, 60, 35)
        self._use(self.rice, 90, 65)
        self._use(self.rice, 1000, 200)  # older than 3 months: not counted
        self._use(self.oil, 9, 10)
        plan = self._plan()
        rice, oil = self._line(plan), self._line(plan, self.oil)
        self.assertEqual((rice.used_qty, rice.suggested_qty, rice.requested_qty), (60, 60, 60))
        self.assertEqual((oil.used_qty, oil.requested_qty), (3, 3), 'used in one month of three: 9 / 3')
        self.assertEqual(plan.trend_periods, 3)
        self.assertIn('3 months', plan.trend_note)
        self.assertFalse(rice.requested_edited, 'filled by the system, not typed')

    def test_on_hand_adjustment_and_rounding(self):
        self._use(self.rice, 10, 5)
        self._use(self.rice, 10, 35)
        self._use(self.rice, 10, 65)
        self._use(self.flour, 10, 5)
        self._stock(self.rice, self.wh_gulshan.lot_stock_id, 4)
        self.plan_setup.trend_adjust = 10
        plan = self._plan()
        rice = self._line(plan)
        self.assertEqual((rice.used_qty, rice.on_hand_qty, rice.suggested_qty), (10, 4, 7), '10 × 1.1 − 4 = 7')
        flour = self._line(plan, self.flour)
        self.assertAlmostEqual(flour.used_qty, 3.33, places=2)
        self.assertAlmostEqual(flour.suggested_qty, 3.67, places=2, msg='kg: rounded up to the unit rounding')
        self._stock(self.rice, self.wh_gulshan.lot_stock_id, 100)
        plan.with_user(self.planner).action_refresh()
        self.assertEqual((rice.suggested_qty, rice.requested_qty), (0, 0), 'never below 0')
        self.plan_setup.write({'trend_adjust': 0, 'trend_periods': 1})
        plan.with_user(self.planner).action_refresh()
        self.assertEqual((rice.used_qty, plan.trend_periods), (10, 1))

    def test_units_are_rounded_up_to_whole_pieces(self):
        self._use(self.rice, 10, 5)
        self._use(self.rice, 0.5, 35)
        plan = self._plan()
        self.assertEqual(self._line(plan).suggested_qty, 6, 'used for 2 months: 10.5 / 2 = 5.25 → 6 pieces')

    def test_only_use_counts_and_returns_are_deducted(self):
        here = self.wh_gulshan.lot_stock_id
        out = self._use(self.rice, 40, 5)
        self._move(self.rice, self.customers, here, 10, 4, origin_returned_move_id=out.id)
        self._stock(self.rice, here, 50)
        self._move(self.rice, here, self.wh_johar.lot_stock_id, 50, 6)  # a transfer: not use
        production = self.env['stock.location'].search([('usage', '=', 'production')], limit=1)
        self._stock(self.oil, here, 6)
        self._move(self.oil, here, production, 6, 6)  # consumed (kitchen): use
        self._stock(self.oil, here, 5)
        inventory = self.env['stock.location'].search([('usage', '=', 'inventory')], limit=1)
        self._move(self.oil, here, inventory, 5, 6)  # a stock count: not use
        plan = self._plan(period='weekly')
        self.assertEqual(self._line(plan).used_qty, 30, '40 given out − 10 returned; the transfer is not use')
        self.assertEqual(self._line(plan, self.oil).used_qty, 6)
        self.assertEqual(plan.trend_periods, 1, 'a new location: only the weeks it existed')

    def test_sub_locations_count_for_their_location(self):
        shelf = self.env['stock.location'].create(
            {'name': 'PL Shelf', 'usage': 'internal', 'location_id': self.wh_gulshan.lot_stock_id.id})
        self._stock(self.rice, shelf, 12)
        self._move(self.rice, shelf, self.customers, 12, 3)
        plan = self._plan(period='weekly')
        self.assertEqual(self._line(plan).used_qty, 12)
        other = self._plan(warehouse=self.wh_lahore, period='weekly')
        self.assertFalse(other.product_line_ids, 'another location used nothing')

    def test_new_location_has_nothing_to_average(self):
        plan = self._plan(warehouse=self.wh_lahore)
        self.assertFalse(plan.product_line_ids)
        self.assertEqual(plan.trend_periods, 0)
        self.assertIn('type the quantities', plan.trend_note)
        self._request(plan, 5)
        self.assertTrue(self._line(plan).requested_edited)

    def test_refresh_keeps_what_was_typed(self):
        self._use(self.rice, 30, 5)
        self._use(self.oil, 30, 5)
        plan = self._plan()
        self._request(plan, 99)
        self._request(plan, 7, self.flour)  # added by hand, never used here
        self._use(self.rice, 60, 6)
        self._use(self.oil, 30, 6)
        plan.with_user(self.planner).action_refresh()
        rice, oil = self._line(plan), self._line(plan, self.oil)
        self.assertEqual((rice.used_qty, rice.requested_qty), (90, 99), 'typed: kept')
        self.assertEqual((oil.used_qty, oil.requested_qty), (60, 60), 'not typed: follows the trend')
        self.assertEqual(self._line(plan, self.flour).requested_qty, 7)
        with self.assertRaises(UserError):
            rice.with_user(self.planner).used_qty = 1
        # moving the plan to another location reads that location
        plan.with_user(self.planner).location_dest_id = self.wh_lahore.lot_stock_id
        self.assertFalse(self._line(plan, self.oil), 'untyped lines of the old location go')
        self.assertEqual((self._line(plan).used_qty, self._line(plan).requested_qty), (0, 99))
        plan.with_user(self.planner).action_submit()
        with self.assertRaises(UserError):
            plan.with_user(self.planner).action_refresh()


@tagged('post_install', '-at_install')
class TestPrograms(PlanningCase):
    """Each plan is for one program: Avg. Used reads the program's own
    operation types, wherever the goods went."""

    def _type(self, warehouse, name='PL Delivery'):
        return self.env['stock.picking.type'].create({
            'name': name, 'code': 'outgoing', 'sequence_code': 'PLD', 'warehouse_id': warehouse.id,
            'default_location_src_id': warehouse.lot_stock_id.id})

    def test_program_counts_its_operation_types_wherever_goods_go(self):
        here = self.wh_gulshan.lot_stock_id
        delivery = self._type(self.wh_gulshan)
        program = self.env['planning.program'].create({'name': 'PL Medical', 'operation_type_ids': [(6, 0, delivery.ids)]})
        transit = self.env['stock.location'].create({'name': 'PL ME Transit', 'usage': 'transit'})
        shelf = self.env['stock.location'].create({'name': 'PL Shelf', 'usage': 'internal', 'location_id': here.id})
        self._stock(self.rice, here, 100)
        out = self._move(self.rice, here, transit, 40, 5, picking_type_id=delivery.id)  # to a transit: use
        self._move(self.rice, transit, here, 10, 4, origin_returned_move_id=out.id)  # came back
        self._move(self.rice, here, self.customers, 20, 5)  # another program's (no type): not this one
        self._move(self.rice, here, shelf, 5, 5, picking_type_id=delivery.id)  # stays in the location
        plan = self._plan(program_id=program.id)
        self.assertEqual(self._line(plan).used_qty, 30, '40 out − 10 back (a new location: one month)')
        self.assertIn('PL Delivery', plan.program_how)
        general = self._plan()  # the program without types: what went to customers
        self.assertEqual(self._line(general).used_qty, 20)

    def test_a_program_type_counts_in_every_warehouse(self):
        kind_gulshan = self.wh_gulshan._program_type('planning')
        kind_lahore = self.wh_lahore._program_type('planning')
        self.assertTrue(kind_gulshan and kind_lahore and kind_gulshan != kind_lahore)
        program = self.env['planning.program'].create({'name': 'PL Kind',
                                                       'operation_type_ids': [(6, 0, kind_gulshan.ids)]})
        lahore = self.wh_lahore.lot_stock_id
        self._stock(self.oil, lahore, 9)
        self._move(self.oil, lahore, self.customers, 9, 5, picking_type_id=kind_lahore.id)
        plan = self._plan(warehouse=self.wh_lahore, program_id=program.id, period='weekly')
        self.assertEqual(self._line(plan, self.oil).used_qty, 9, "Lahore's type of the same kind counts")

    def test_product_categories_limit_the_products(self):
        category = self.env['product.category'].create({'name': 'PL Grains'})
        self.rice.categ_id = category
        program = self.env['planning.program'].create({'name': 'PL Ration', 'category_ids': [(6, 0, category.ids)]})
        self._use(self.rice, 6, 3)
        self._use(self.oil, 6, 3)
        plan = self._plan(program_id=program.id, period='weekly')
        self.assertEqual(plan.product_line_ids.product_id, self.rice)

    def test_drafts_follow_new_use_every_night_and_on_confirm(self):
        plan = self._plan(period='weekly', start=self.d(1))
        self.assertFalse(plan.product_line_ids)
        self._use(self.rice, 7, 2)
        self._use(self.oil, 3, 2)
        self.env['monthly.planning']._cron_refresh_drafts()
        self.assertEqual(self._line(plan).used_qty, 7, 'the nightly refresh reads the new use')
        self._request(plan, 50)  # typed: kept
        self._use(self.oil, 4, 1)
        plan.with_user(self.planner).action_submit()
        self.assertEqual(self._line(plan, self.oil).used_qty, 7, 'read again on Confirm')
        self.assertEqual(self._line(plan).requested_qty, 50)
        self.assertNotIn(plan, self.env['monthly.planning']._cron_refresh_drafts(), 'confirmed: not refreshed')

    def test_one_consolidated_plan_per_program(self):
        kitchen = self.env['planning.program'].create({'name': 'PL Kitchen'})
        a, b = self._plan(), self._plan(program_id=kitchen.id)
        self._request(a, 1)
        self._request(b, 2)
        (a | b).with_user(self.planner).action_submit()
        self.assertNotEqual(a.consolidated_id, b.consolidated_id)
        self.assertEqual(b.consolidated_id.program_id, kitchen)
        self.assertIn('PL Kitchen', b.consolidated_id.name)
        self.assertIn('PL Kitchen', b.name)
        nxt = self.env['monthly.planning'].browse(b.with_user(self.planner).action_copy_next()['res_id'])
        self.assertEqual(nxt.program_id, kitchen)

    def test_schedule_one_plan_per_location_and_program(self):
        kitchen = self.env['planning.program'].create({'name': 'PL Kitchen'})
        schedule = self.env['planning.schedule'].with_user(self.head).create({
            'period': 'weekly', 'weekday': str(self.today.weekday()), 'periods_ahead': 1,
            'location_ids': [(6, 0, self.wh_gulshan.lot_stock_id.ids)],
            'program_ids': [(6, 0, (self.general | kitchen).ids)]})
        plans = schedule._create_plans()
        self.assertEqual(plans.program_id, self.general | kitchen)
        self.assertFalse(schedule._create_plans(), 'once')

    def test_default_operation_types_of_the_program_modules(self):
        welfare = self.env.ref('bn_planning.program_welfare')
        Type = self.env['stock.picking.type'].with_context(active_test=False)
        types = Type.search([('program_type', '=', 'welfare')])
        if not types:
            self.skipTest('Welfare is not installed')
        welfare.operation_type_ids = False
        self.env['planning.program']._setup_default_types()
        self.assertEqual(welfare.operation_type_ids, types)
        welfare.operation_type_ids = types[:1]
        self.env['planning.program']._setup_default_types()
        self.assertEqual(welfare.operation_type_ids, types[:1], 'changed by hand: kept')


@tagged('post_install', '-at_install')
class TestPlans(PlanningCase):

    def test_period_end_dates(self):
        self.assertEqual(period_end('daily', date(2026, 12, 3)), date(2026, 12, 3))
        self.assertEqual(period_end('weekly', date(2026, 12, 3)), date(2026, 12, 9))
        self.assertEqual(period_end('monthly', date(2026, 12, 15)), date(2027, 1, 14))
        self.assertEqual(period_end('monthly', date(2028, 1, 31)), date(2028, 2, 28), 'leap year: 29 Feb − 1')
        plan = self._plan(period='weekly', start=self.d(2))
        self.assertEqual(plan.to_date, self.d(8))
        self.assertEqual((plan.plan_kind, plan.node_id, plan.warehouse_id), ('location', self.gulshan, self.wh_gulshan))
        self.assertIn(self.wh_gulshan.lot_stock_id.display_name, plan.name)

    def test_one_plan_per_location_for_any_day(self):
        self._plan()
        with self.assertRaisesRegex(ValidationError, 'one plan per program for any day'), self.env.cr.savepoint():
            self._plan(start=self.d(10))
        with self.assertRaisesRegex(ValidationError, 'one plan per program for any day'), self.env.cr.savepoint():
            self._plan(period='weekly', start=self.d(5))  # a week inside the month
        kitchen = self.env['planning.program'].create({'name': 'PL Kitchen'})
        self._plan(program_id=kitchen.id)  # another program, same days
        self._plan(warehouse=self.wh_lahore)  # another location
        self._plan(start=self.d(40))  # after this one

    def test_a_location_is_required_and_must_have_a_branch(self):
        Plan = self.env['monthly.planning'].with_user(self.planner)
        with self.assertRaisesRegex(ValidationError, 'Location'):
            Plan.create({'period': 'monthly', 'from_date': self.d(1), 'program_id': self.general.id})
        self.env.transaction.clear()
        with self.assertRaisesRegex(ValidationError, 'Program'):
            Plan.create({'period': 'monthly', 'from_date': self.d(1),
                         'location_dest_id': self.wh_gulshan.lot_stock_id.id})
        self.env.transaction.clear()
        bare = self.env['stock.location'].create({'name': 'PL Bare', 'usage': 'internal'})
        with self.assertRaisesRegex(ValidationError, 'no Branch / Site'):
            self._plan(location_dest_id=bare.id)

    def test_branch_and_warehouse_follow_the_location(self):
        shelf = self.env['stock.location'].create(
            {'name': 'PL Shelf J', 'usage': 'internal', 'location_id': self.wh_johar.lot_stock_id.id})
        plan = self._plan(location_dest_id=shelf.id)
        self.assertEqual((plan.location_dest_id, plan.node_id, plan.warehouse_id), (shelf, self.johar, self.wh_johar))
        plan.with_user(self.planner).location_dest_id = self.wh_lahore.lot_stock_id
        self.assertEqual((plan.node_id, plan.warehouse_id), (self.lahore, self.wh_lahore))

    def test_plan_cannot_end_in_the_past(self):
        with self.assertRaisesRegex(ValidationError, 'past'):
            self._plan(period='daily', start=self.d(-1))

    def test_close_cron(self):
        plan = self._plan(period='daily')
        self.env.flush_all()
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
        self._use(self.rice, 4, 3)
        plan = self._plan(period='weekly', start=self.d(1))
        action = plan.with_user(self.planner).action_copy_next()
        nxt = self.env['monthly.planning'].browse(action['res_id'])
        self.assertEqual((nxt.from_date, nxt.to_date, nxt.location_dest_id),
                         (self.d(8), self.d(14), self.wh_gulshan.lot_stock_id))
        self.assertTrue(self._line(nxt).used_qty, 'filled from what the location used')

    def test_form_adds_lines_by_hand_without_suggestions(self):
        """A location with no earlier use suggests nothing: the products are
        added by hand. The form also sends the columns it shows untouched
        (Approved Qty 0, empty Remarks...): the plan is saved, on create and
        on edit, but a real Approved Qty is still refused in Draft."""
        location = self.wh_lahore.lot_stock_id
        form_line = lambda product, qty: (0, 0, {
            'from_trend': False, 'product_id': product.id, 'used_qty': 0, 'suggested_qty': 0,
            'requested_qty': qty, 'approved_qty': 0, 'remarks': False})
        plan = self.env['monthly.planning'].with_user(self.planner).create({
            'program_id': self.general.id, 'location_dest_id': location.id, 'period': 'monthly',
            'from_date': self.today, 'product_line_ids': [form_line(self.oil, 123)]})
        self.assertFalse(plan.product_line_ids.filtered('from_trend'), 'nothing suggested here')
        self.assertEqual(self._line(plan, self.oil).requested_qty, 123)
        plan.with_user(self.planner).write({'product_line_ids': [form_line(self.flour, 7)]})
        line = self._line(plan, self.flour)
        self.assertEqual(line.requested_qty, 7)
        # the form sends a saved line again with its untouched values
        line.with_user(self.planner).write({'requested_qty': 8, 'approved_qty': 0, 'remarks': False})
        self.assertEqual(line.requested_qty, 8)
        with self.assertRaisesRegex(UserError, 'In Draft'):
            line.with_user(self.planner).write({'approved_qty': 5})
        with self.assertRaisesRegex(UserError, 'In Draft'):
            plan.with_user(self.planner).write({'product_line_ids': [(0, 0, dict(
                form_line(self.rice, 1)[2], approved_qty=4))]})
        with self.assertRaisesRegex(UserError, 'filled by the system'):
            line.with_user(self.planner).write({'used_qty': 3})
        plan.with_user(self.planner).action_submit()
        self.assertEqual((plan.state, self._line(plan.consolidated_id, self.oil).requested_qty), ('submitted', 123))

    def test_no_source_location(self):
        """No store is chosen: Confirm, the Manager's approval and the
        shortfall need none; the goods leave from the warehouse holding them."""
        self.assertNotIn('source_location_id', self.env['monthly.planning']._fields)
        self.assertNotIn('source_location_id', self.env['planning.setup']._fields)
        plan = self._plan()
        self._request(plan, 5)
        plan.with_user(self.planner).action_submit()
        cons = plan.consolidated_id
        self.assertIn(plan.location_dest_id.display_name, cons.name, 'named after its location')
        self.assertTrue(cons.with_user(self.head).action_shortfall())
        cons.with_user(self.head).action_approve()
        cons.with_user(self.hod).action_hod_approve()
        self.assertEqual(plan.state, 'approved')


@tagged('post_install', '-at_install')
class TestConsolidation(PlanningCase):

    def test_the_example_1500_to_750(self):
        """3 locations ask 500 Pcs each: one consolidated plan each; the
        Manager consolidates them (1500); the HOD makes it 750: each location
        gets 250; then nobody changes it."""
        plans = self.env['monthly.planning']
        for warehouse in (self.wh_gulshan, self.wh_johar, self.wh_lahore):
            plan = self._plan(warehouse=warehouse)
            self._request(plan, 500)
            plan.with_user(self.planner).action_submit()
            plans |= plan
        self.assertEqual(len(plans.consolidated_id), 3, 'one consolidated plan per location plan')
        self.assertEqual(set(plans.consolidated_id.mapped('state')), {'submitted'})
        oldest = plans[0].consolidated_id
        with self.assertRaises(AccessError):
            plans.consolidated_id.with_user(self.planner).action_consolidate()
        action = plans.consolidated_id.with_user(self.head).action_consolidate()
        cons = plans.consolidated_id
        self.assertEqual((cons, action['res_id']), (oldest, oldest.id), 'merged into the oldest')
        self.assertEqual(self.env['monthly.planning'].search_count(
            [('plan_kind', '=', 'consolidated'), ('location_plan_ids', 'in', plans.ids)]), 1, 'the others are removed')
        self.assertIn('3 locations', cons.name)
        self.assertEqual(self._line(cons).requested_qty, 1500)
        with self.assertRaises(AccessError):
            cons.with_user(self.planner).action_approve()
        self._approve(cons)
        self.assertEqual((cons.state, self._line(cons).approved_qty), ('manager', 1500))
        with self.assertRaises(UserError):
            self._line(cons).with_user(self.head).approved_qty = 100
        with self.assertRaises(UserError):
            self._line(plans[0]).with_user(self.planner).requested_qty = 900
        cons.with_user(self.hod).write({'product_line_ids': [(1, self._line(cons).id, {'approved_qty': 750})]})
        cons.with_user(self.hod).action_hod_approve()
        self.assertEqual(set(plans.mapped('state')), {'approved'})
        self.assertEqual([self._line(p).approved_qty for p in plans], [250, 250, 250])
        with self.assertRaises(UserError):
            self._line(plans[0]).with_user(self.planner).requested_qty = 300

    def test_consolidate_same_program_and_waiting_only(self):
        a, b = self._plan(), self._plan(warehouse=self.wh_lahore)
        kitchen = self.env['planning.program'].create({'name': 'PL Kitchen'})
        c = self._plan(warehouse=self.wh_johar, program_id=kitchen.id)
        for plan in (a, b, c):
            self._request(plan, 4)
            plan.with_user(self.planner).action_submit()
        with self.assertRaisesRegex(UserError, 'same program'):
            (a | b | c).consolidated_id.with_user(self.head).action_consolidate()
        with self.assertRaisesRegex(UserError, 'at least two'):
            a.consolidated_id.with_user(self.head).action_consolidate()
        with self.assertRaisesRegex(UserError, 'consolidated plan'):
            # a location plan is not a consolidated plan
            (a | b).with_user(self.head).action_consolidate()
        b.consolidated_id.with_user(self.head).action_approve()
        with self.assertRaisesRegex(UserError, 'waiting for the Manager'):
            (a | b).consolidated_id.with_user(self.head).action_consolidate()
        self.assertEqual(len((a | b | c).consolidated_id), 3, 'nothing merged')

    def test_consolidate_different_dates_spans_them(self):
        a = self._plan(period='weekly', start=self.d(1))
        b = self._plan(warehouse=self.wh_lahore, start=self.d(3))
        for plan in (a, b):
            self._request(plan, 2)
            plan.with_user(self.planner).action_submit()
        (a | b).consolidated_id.with_user(self.head).action_consolidate()
        cons = a.consolidated_id
        self.assertEqual(b.consolidated_id, cons)
        self.assertEqual((cons.period, cons.from_date, cons.to_date), ('custom', self.d(1), b.to_date))
        self.assertEqual(self._line(cons).requested_qty, 4)

    def test_avg_used_and_suggested_add_up(self):
        self._use(self.rice, 30, 5)
        self._use(self.rice, 15, 5, warehouse=self.wh_lahore)
        a, b = self._plan(period='weekly'), self._plan(warehouse=self.wh_lahore, period='weekly')
        (a | b).with_user(self.planner).action_submit()
        cons = self._consolidated(a | b)
        line = self._line(cons)
        self.assertEqual((line.used_qty, line.suggested_qty, line.requested_qty), (45, 45, 45))

    def test_other_periods_get_their_own_consolidated_plan(self):
        a = self._plan()
        b = self._plan(warehouse=self.wh_lahore, period='weekly')
        self._request(a, 1)
        self._request(b, 1)
        (a | b).with_user(self.planner).action_submit()
        self.assertEqual(len(a.consolidated_id | b.consolidated_id), 2)

    def test_uneven_share(self):
        cons, plans = self._approved([(self.wh_gulshan, 100), (self.wh_johar, 200), (self.wh_lahore, 33)], 100)
        self.assertEqual([self._line(p).approved_qty for p in plans], [30, 60, 10])

    def test_late_plan_after_the_hod(self):
        """A plan confirmed after the HOD approved the others comes on its own."""
        cons, plans = self._approved([(self.wh_gulshan, 10)])
        late = self._plan(warehouse=self.wh_lahore)
        self._request(late, 5)
        late.with_user(self.planner).action_submit()
        self.assertNotEqual(late.consolidated_id, cons)
        self.assertEqual((late.consolidated_id.state, self._line(cons).requested_qty), ('submitted', 10))
        with self.assertRaisesRegex(UserError, 'waiting for the Manager'):
            (cons | late.consolidated_id).with_user(self.head).action_consolidate()

    def test_withdraw_send_back_and_back_to_hod(self):
        a, b = self._plan(), self._plan(warehouse=self.wh_lahore)
        self._request(a, 10)
        self._request(b, 20)
        (a | b).with_user(self.planner).action_submit()
        cons = self._consolidated(a | b)
        b.with_user(self.planner).action_withdraw()
        self.assertEqual((b.state, self._line(cons).requested_qty), ('draft', 10))
        self.assertNotIn('2 locations', cons.name)
        b.with_user(self.planner).action_submit()
        self.assertNotEqual(b.consolidated_id, cons, 'back on its own')
        cons = self._consolidated(a | b)
        self._approve(cons)
        wizard = self.env['planning.reset.wizard'].with_user(self.head).create(
            {'plan_ids': [(6, 0, cons.ids)], 'location_plan_ids': [(6, 0, a.ids)], 'reason': 'Too much'})
        wizard.action_confirm()
        self.assertEqual((a.state, b.state, cons.state), ('draft', 'submitted', 'submitted'))
        self._approve(cons)
        cons.with_user(self.hod).action_hod_approve()
        cons.with_user(self.head)._reset_draft('Wrong figure')
        self.assertEqual((cons.state, b.state, self._line(b).approved_qty), ('manager', 'submitted', 0))
        b.with_user(self.planner).action_withdraw()
        self.assertFalse(cons.exists(), 'empty: the consolidated plan goes')


@tagged('post_install', '-at_install')
class TestTransfer(PlanningCase):

    def test_transfer_200_then_rest(self):
        self._stock(self.rice, self.store, 1000)
        cons, plans = self._approved([(self.wh_gulshan, 500), (self.wh_johar, 500), (self.wh_lahore, 500)], 750)
        plan = plans[0]
        line = self._line(plan)
        line.with_user(self.planner).transfer_qty = 200
        plan.with_user(self.planner).action_transfer()
        self.assertEqual((line.transferred_qty, line.remaining_qty, line.transfer_qty), (200, 50, 0))
        picking = line.move_ids.picking_id
        self.assertEqual((picking.location_id, picking.location_dest_id), (self.store, self.wh_gulshan.lot_stock_id))
        with self.assertRaisesRegex(ValidationError, 'at most 50'):
            line.with_user(self.planner).transfer_qty = 60
        picking.move_ids.quantity = 200
        picking.move_ids.picked = True
        picking.sudo().button_validate()
        self.assertEqual(line.received_qty, 200)
        line.with_user(self.planner).transfer_qty = 50
        plan.with_user(self.planner).action_transfer()
        self.assertEqual((plan.state, cons.state), ('done', 'approved'))
        for other in plans[1:]:
            self._line(other).with_user(self.planner).transfer_qty = 250
            other.with_user(self.planner).action_transfer()
        self.assertEqual(cons.state, 'done')

    def test_planned_transfers_are_not_use(self):
        """Goods sent to a location by its plan are not its use."""
        self._stock(self.rice, self.store, 100)
        cons, plans = self._approved([(self.wh_gulshan, 50)])
        self._line(plans).with_user(self.planner).transfer_qty = 50
        plans.with_user(self.planner).action_transfer()
        picking = self._line(plans).move_ids.picking_id
        picking.move_ids.quantity = 50
        picking.move_ids.picked = True
        picking.sudo().button_validate()
        nxt = self._plan(start=plans.to_date + timedelta(days=1))
        self.assertFalse(self._line(nxt))

    def test_cancelled_transfer_frees_the_quantity(self):
        self._stock(self.rice, self.store, 100)
        cons, plans = self._approved([(self.wh_gulshan, 50)])
        line = self._line(plans)
        line.with_user(self.planner).transfer_qty = 50
        plans.with_user(self.planner).action_transfer()
        line.move_ids.picking_id.action_cancel()
        self.assertEqual((line.transferred_qty, plans.state), (0, 'approved'))

    def test_backorder_stays_on_the_plan_line(self):
        """Only 30 of 50 are there: the transfer is validated with a backorder
        of 20. The backorder still counts for the plan line: nothing is left
        to transfer again and the plan is done."""
        self._stock(self.rice, self.store, 30)
        cons, plans = self._approved([(self.wh_gulshan, 50)])
        line = self._line(plans)
        line.with_user(self.planner).transfer_qty = 50
        plans.with_user(self.planner).action_transfer()
        picking = line.move_ids.picking_id
        picking.action_assign()
        self.assertEqual(picking.move_ids.quantity, 30)
        action = picking.button_validate()
        Form(self.env['stock.backorder.confirmation'].with_context(action['context'])).save().process()
        backorder = self.env['stock.picking'].search([('backorder_id', '=', picking.id)])
        self.assertTrue(backorder, 'the 20 missing went to a backorder')
        self.assertEqual(backorder.move_ids.planning_product_id, line, 'the backorder keeps the plan line')
        self.assertEqual((line.transferred_qty, line.received_qty, line.remaining_qty), (50, 30, 0))
        self.assertEqual(plans.state, 'done')
        with self.assertRaisesRegex(UserError, 'Done'):
            line.with_user(self.planner).transfer_qty = 20

    def test_shortfall_from_the_form_is_kept_on_the_plan(self):
        """The wizard filled through its form (what the browser sends): the
        requisition is recorded on the plan lines, so Difference Only then
        orders nothing twice."""
        self._stock(self.rice, self.store, 100)
        cons, plans = self._approved([(self.wh_gulshan, 300)])
        action = cons.with_user(self.buyer).action_shortfall()
        wizard = Form(self.env['monthly.planning.pr.wizard'].with_user(self.buyer).with_context(action['context']))
        wizard.save().action_confirm()
        requisition = self._line(cons).purchase_requisition_ids
        self.assertEqual(requisition.line_ids.mapped('product_qty'), [200])
        again = cons.with_user(self.buyer).action_shortfall()
        self.assertEqual(again['context'].get('default_mode'), 'difference')
        wizard = Form(self.env['monthly.planning.pr.wizard'].with_user(self.buyer).with_context(again['context'])).save()
        rice = wizard.line_ids.filtered(lambda l: l.product_id == self.rice)
        self.assertEqual((rice.already_ordered_qty, rice.order_qty), (200, 0), 'nothing ordered twice')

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
        self.assertEqual((rice.demand_qty, rice.on_hand_qty, rice.need_qty, rice.order_qty), (400, 100, 300, 300))
        wizard.action_confirm()
        self.assertTrue(self._line(cons).purchase_requisition_ids)

    def test_shortfall_never_counts_the_receiving_warehouse(self):
        """Gulshan asks 100 and holds 70 itself: its own stock is not a supply.
        Lahore's 30 is: 70 are ordered; no supply transfer is made (the plan's
        transfers take the goods where they are)."""
        self._stock(self.rice, self.wh_gulshan.lot_stock_id, 70)
        self._stock(self.rice, self.wh_lahore.lot_stock_id, 30)
        cons, plans = self._approved([(self.wh_gulshan, 100)])
        action = cons.with_user(self.buyer).action_shortfall()
        wizard = Form(self.env['monthly.planning.pr.wizard'].with_user(self.buyer).with_context(
            action['context'])).save()
        rice = wizard.line_ids
        self.assertEqual((rice.on_hand_qty, rice.need_qty, rice.order_qty), (30, 70, 70), 'only Lahore counts')
        wizard.action_confirm()
        self.assertFalse(self._line(cons).supply_picking_ids)
        self.assertEqual(self._line(cons).purchase_requisition_ids.line_ids.product_qty, 70)

    def test_shortfall_leaves_what_other_approved_plans_still_send(self):
        """Johar holds 80 rice; an approved plan still has 30 to send: 50 are
        free for this plan."""
        self._stock(self.rice, self.wh_johar.lot_stock_id, 80)
        self._approved([(self.wh_lahore, 30)], start=self.d(60))
        cons, plans = self._approved([(self.wh_gulshan, 100)])
        wizard = self.env['monthly.planning.pr.wizard'].with_user(self.buyer).with_context(
            cons.with_user(self.buyer).action_shortfall()['context']).create({})
        rice = wizard.line_ids
        self.assertEqual((rice.on_hand_qty, rice.need_qty, rice.order_qty), (50, 50, 50))

    def test_transfer_from_the_warehouse_holding_the_goods(self):
        """No store is chosen: the transfer starts in the warehouse holding
        everything (its Monthly Planning type), the storekeeper may change the
        source on it and the goods leave from there."""
        self._stock(self.rice, self.wh_johar.lot_stock_id, 5)
        self._stock(self.rice, self.store, 100)
        shelf = self.env['stock.location'].create({'name': 'PL Shelf', 'location_id': self.store.id})
        self._stock(self.rice, shelf, 40)
        cons, plans = self._approved([(self.wh_gulshan, 30)])
        line = self._line(plans)
        line.with_user(self.planner).transfer_qty = 30
        plans.with_user(self.planner).action_transfer()
        picking = line.move_ids.picking_id
        self.assertEqual(picking.picking_type_id, self.central._program_type('planning'), 'Johar holds only 5')
        self.assertEqual((picking.location_id, picking.location_dest_id), (self.store, self.wh_gulshan.lot_stock_id))
        picking.location_id = shelf
        self.assertEqual(picking.move_line_ids.location_id, shelf)
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual(self.rice.with_context(location=shelf.id).qty_available, 10)
        self.assertEqual((line.transferred_qty, line.received_qty), (30, 30))

    def test_transfer_never_from_the_plans_own_location(self):
        """Gulshan holds the rice itself: it is not sent from Gulshan to Gulshan."""
        self._stock(self.rice, self.wh_gulshan.lot_stock_id, 100)
        self._stock(self.rice, self.store, 10)
        cons, plans = self._approved([(self.wh_gulshan, 30)])
        self._line(plans).with_user(self.planner).transfer_qty = 30
        plans.with_user(self.planner).action_transfer()
        picking = self._line(plans).move_ids.picking_id
        self.assertNotEqual(picking.location_id, self.wh_gulshan.lot_stock_id)
        self.assertEqual(picking.location_id, self.store, 'the one holding the most')


@tagged('post_install', '-at_install')
class TestImport(PlanningCase):

    def test_excel_import_reads_the_first_sheet(self):
        import openpyxl
        plan = self._plan(period='weekly')
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = 'Anything'
        sheet.append(['Date', 'Product', 'Quantity'])
        sheet.append([self.d(2), 'PL Rice', 7])
        sheet.append([self.d(3), 'PL Rice', 2])
        sheet.append([None, 'No Such Product', 1])
        other = book.create_sheet('Second')
        other.append(['Date', 'Product', 'Quantity'])
        other.append([self.d(2), 'PL Oil', 3])
        data = io.BytesIO()
        book.save(data)
        wizard = self.env['import.monthly.planning.wizard'].with_user(self.planner).create({
            'monthly_planning_id': plan.id, 'file_data': base64.b64encode(data.getvalue())})
        wizard.action_import()
        self.assertEqual(self._line(plan).requested_qty, 9)
        self.assertTrue(self._line(plan).requested_edited)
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
        self.assertEqual(Plan.search([('id', '=', ours.consolidated_id.id)]), ours.consolidated_id)
        lines = self.env['monthly.planning.product'].with_user(self.branch_planner).search(
            [('plan_id', 'in', (ours | theirs).ids)])
        self.assertEqual(lines.plan_id, ours)

    def test_auditor_reads_only(self):
        plan = self._plan()
        line = self._request(plan, 2)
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
        self._approve(cons)
        with self.assertRaises(AccessError):
            cons.with_user(self.head).action_hod_approve()
        cons.with_user(self.hod).action_hod_approve()
        self.assertEqual(cons.approved_by_id, self.hod)

    def test_planning_setup_by_the_planning_manager(self):
        """Master Setup › Planning › Planning Setup: one per company, read by
        every planning user, changed by the Planning Manager only; the
        company keeps no planning fields."""
        self.assertFalse([f for f in self.env['res.company']._fields if f.startswith('planning_')])
        Setup = self.env['planning.setup']
        action = Setup.with_user(self.head).action_open()
        setup = Setup.browse(action['res_id'])
        self.assertEqual((action['res_model'], setup, setup.company_id), ('planning.setup', self.plan_setup,
                                                                          self.env.company))
        self.assertEqual(Setup._for_company(), setup, 'one per company')
        self.assertEqual(setup.with_company(self.env.company).display_name, 'Planning Setup')
        self.assertEqual(setup.with_user(self.planner).trend_periods, 3, 'planning users read it')
        with self.assertRaises(AccessError):
            setup.with_user(self.planner).trend_periods = 6
        with self.assertRaises(AccessError):
            Setup.with_user(self.head).create({'company_id': self.env.company.id})
        setup.with_user(self.head).write({'trend_periods': 6, 'trend_adjust': 5})
        self.assertEqual((setup.trend_periods, setup.trend_adjust), (6, 5))
        with self.assertRaises(ValidationError):
            setup.with_user(self.head).trend_periods = 0
        with self.assertRaises(ValidationError):
            setup.with_user(self.head).trend_adjust = -100
        # changes are tracked in its chatter
        self.env.flush_all()
        self.env.cr.precommit.run()
        self.assertTrue(setup.message_ids.tracking_value_ids, 'the change is in the chatter')
        # a new company gets its own with the defaults
        company = self.env['res.company'].create({'name': 'PL Other Company'})
        other = Setup._for_company(company)
        self.assertEqual((other.company_id, other.trend_periods, other.trend_adjust, other.cover_periods),
                         (company, 3, 0, 1))
        menu = self.env.ref('bn_planning.planning_setup_menu')
        self.assertEqual(menu.parent_id.parent_id, self.env.ref('bn_master_setup.master_setup_menu'))
        self.assertTrue(self.head.has_group('bn_master_setup.master_setup_root_group'),
                        'a Planning Manager sees Master Setup')


@tagged('post_install', '-at_install')
class TestSchedules(PlanningCase):

    def _schedule(self, period, locations=None, **vals):
        locations = locations or self.wh_gulshan.lot_stock_id
        return self.env['planning.schedule'].with_user(self.head).create(
            dict({'period': period, 'location_ids': [(6, 0, locations.ids)],
                  'program_ids': [(6, 0, self.general.ids)]}, **vals))

    def test_dates_and_defaults(self):
        wed = date(2026, 12, 2)
        self.assertEqual(self._schedule('daily', periods_ahead=3)._starts(wed),
                         [wed, date(2026, 12, 3), date(2026, 12, 4)])
        self.assertEqual(self._schedule('weekly', weekday='0', periods_ahead=2)._starts(wed),
                         [date(2026, 11, 30), date(2026, 12, 7)])
        self.assertEqual(self._schedule('monthly', month_day=15, periods_ahead=2)._starts(wed),
                         [date(2026, 11, 15), date(2026, 12, 15)])
        self.assertEqual(self._schedule('daily').periods_ahead, 7)
        schedule = self._schedule('weekly', (self.wh_gulshan | self.wh_lahore).lot_stock_id)
        self.assertTrue(schedule.name.startswith('Weekly plan: PL General · '))
        self.assertIn(self.wh_lahore.lot_stock_id.display_name, schedule.name)
        with self.assertRaises(ValidationError):
            self._schedule('monthly', month_day=30)

    def test_weekly_schedule_creates_filled_plans_once(self):
        self._use(self.rice, 14, 3)
        schedule = self._schedule('weekly', (self.wh_gulshan | self.wh_lahore).lot_stock_id,
                                  weekday=str(self.today.weekday()))
        schedule.with_user(self.head).action_create_plans()
        plans = schedule.plan_ids
        self.assertEqual(len(plans), 4, '2 weeks x 2 locations')
        self.assertEqual(plans.node_id, self.gulshan | self.lahore)
        self.assertEqual(sorted(set(plans.mapped('from_date'))), [self.today, self.d(7)])
        gulshan = plans.filtered(lambda p: p.node_id == self.gulshan and p.from_date == self.today)
        self.assertEqual(self._line(gulshan).used_qty, 14, 'filled from what the location used')
        self.assertFalse(self.env['planning.schedule']._cron_create_plans())
        self.assertIn('0 plan(s) created', schedule.last_result)

    def test_clash_location_without_branch_and_access(self):
        existing = self._plan(period='monthly', start=self.today)
        schedule = self._schedule('weekly', weekday=str(self.today.weekday()))
        self.assertFalse(schedule._create_plans(), 'the month is planned already')
        self.assertIn(existing.display_name, schedule.last_result)
        bare = self.env['stock.location'].create({'name': 'PS Bare', 'usage': 'internal'})
        bare_schedule = self._schedule('daily', bare, periods_ahead=1)
        self.assertFalse(bare_schedule._create_plans())
        self.assertIn('no Branch / Site', bare_schedule.last_result)
        with self.assertRaises(AccessError):
            schedule.with_user(self.planner).action_create_plans()


@tagged('post_install', '-at_install')
class TestDashboard(PlanningCase):

    def _data(self, user=None, **filters):
        filters = dict({'date_from': fields.Date.to_string(self.d(-40)),
                        'date_to': fields.Date.to_string(self.d(40))}, **filters)
        return self.env['planning.dashboard'].with_user(user or self.head).get_dashboard_data(filters)

    @staticmethod
    def _card(data, key):
        return next(card for card in data['cards']['plans'] if card['key'] == key)

    def test_steps_values_and_branches(self):
        draft = self._plan()
        self._request(draft, 3)
        self._stock(self.rice, self.store, 1000)
        self._approved([(self.wh_johar, 500), (self.wh_lahore, 500)], 600)
        data = self._data()
        Plan = self.env['monthly.planning'].with_user(self.head)
        self.assertIn(draft, Plan.search(self._card(data, 'draft')['domain']))
        self.assertEqual(self._card(data, 'transfer')['count'], 2)
        by_node = data['by_node']
        i = by_node['labels'].index(self.johar.name)
        self.assertEqual((by_node['requested'][i], by_node['approved'][i]), (50000, 30000))
        self.assertNotIn('cash', data)
        recent = {row['id']: row for row in data['recent_plans']}
        self.assertEqual(recent[draft.id]['location'], self.wh_gulshan.lot_stock_id.display_name)
        mine = self._data(user=self.branch_planner)
        self.assertEqual({Plan.browse(r['id']).node_id for r in mine['recent_plans']
                          if r['kind'] == 'Location Plan'}, {self.gulshan})
        options = self.env['planning.dashboard'].with_user(self.head).get_filter_options()
        self.assertIn({'id': self.general.id, 'name': 'PL General'}, options['programs'])
        self.assertEqual(recent[draft.id]['program'], 'PL General')
        other = self.env['planning.program'].create({'name': 'PL Other'})
        self.assertFalse(self._data(program_id=other.id)['recent_plans'], 'filtered by program')


@tagged('post_install', '-at_install')
class TestPreview(PlanningCase):
    """Planning 4.3: the lines appear in the form before it is saved; why a
    plan suggests nothing is said; programs warn about their set-up."""

    def _type(self, name, warehouse=None):
        warehouse = warehouse or self.wh_gulshan
        return self.env['stock.picking.type'].create({
            'name': name, 'code': 'outgoing', 'sequence_code': name[:3].upper(), 'warehouse_id': warehouse.id,
            'default_location_src_id': warehouse.lot_stock_id.id})

    def _new(self, **vals):
        """A plan being made in the form (not saved)."""
        return self.env['monthly.planning'].with_user(self.planner).new(dict({
            'period': 'monthly', 'from_date': self.d(1), 'location_dest_id': self.wh_gulshan.lot_stock_id.id},
            **vals))

    @staticmethod
    def _sent(new):
        """The line commands the form sends when it saves ``new``."""
        return [Command.create({'product_id': line.product_id.id, 'used_qty': line.used_qty,
                                'suggested_qty': line.suggested_qty, 'requested_qty': line.requested_qty,
                                'from_trend': line.from_trend}) for line in new.product_line_ids]

    def test_lines_appear_before_saving(self):
        self._use(self.rice, 30, 5)
        self._use(self.oil, 6, 5)
        new = self._new()
        new._onchange_preview_lines()
        self.assertFalse(new.product_line_ids, 'no program yet: nothing read')
        self.assertIn('Choose the Program', new.fill_note)
        new.program_id = self.general
        new._onchange_preview_lines()
        self.assertEqual(len(new.product_line_ids), 2, 'the lines are there before Save')
        rice = new.product_line_ids.filtered(lambda l: l.product_id == self.rice)
        self.assertEqual((rice.used_qty, rice.suggested_qty, rice.requested_qty, rice.status),
                         (30, 30, 30, 'request'))
        self.assertIn('1 months', new.trend_note)
        plan = self.env['monthly.planning'].with_user(self.planner).create({
            'period': 'monthly', 'from_date': self.d(1), 'location_dest_id': self.wh_gulshan.lot_stock_id.id,
            'program_id': self.general.id, 'product_line_ids': self._sent(new)})
        rice = self._line(plan)
        self.assertEqual(len(plan.product_line_ids), 2, 'saved once, not twice')
        self.assertEqual((rice.used_qty, rice.suggested_qty, rice.requested_qty), (30, 30, 30))
        self.assertTrue(rice.from_trend)
        self.assertFalse(rice.requested_edited)

    def test_typed_and_added_lines_stay_when_the_program_changes(self):
        self._use(self.rice, 30, 5)
        new = self._new(program_id=self.general.id)
        new._onchange_preview_lines()
        new.product_line_ids.requested_qty = 45
        new.product_line_ids += self.env['monthly.planning.product'].new(
            {'product_id': self.flour.id, 'requested_qty': 2})
        unused = self._type('PL Unused Out')
        other = self.env['planning.program'].create({'name': 'PL Other', 'operation_type_ids': [(6, 0, unused.ids)]})
        new.program_id = other  # used nothing: the previewed lines go, typed / added stay
        new._onchange_preview_lines()
        self.assertEqual(len(new.product_line_ids), 2)
        plan = self.env['monthly.planning'].with_user(self.planner).create({
            'period': 'monthly', 'from_date': self.d(1), 'location_dest_id': self.wh_gulshan.lot_stock_id.id,
            'program_id': other.id, 'product_line_ids': self._sent(new)})
        self.assertEqual(self._line(plan).requested_qty, 45)
        self.assertTrue(self._line(plan).requested_edited)
        self.assertEqual(self._line(plan).used_qty, 0, 'not used by this program')
        self.assertEqual(self._line(plan, self.flour).requested_qty, 2)

    def test_a_saved_plan_previews_its_new_program(self):
        self._use(self.rice, 30, 5)
        plan = self._plan()
        kitchen_type = self._type('PL Kitchen Out')
        kitchen = self.env['planning.program'].create({'name': 'PL Kitchen',
                                                       'operation_type_ids': [(6, 0, kitchen_type.ids)]})
        self._stock(self.oil, self.wh_gulshan.lot_stock_id, 8)
        self._move(self.oil, self.wh_gulshan.lot_stock_id, self.customers, 8, 5, picking_type_id=kitchen_type.id)
        new = plan.with_user(self.planner).new(origin=plan)
        new.program_id = kitchen
        new._onchange_preview_lines()
        self.assertEqual(new.product_line_ids.product_id, self.oil, 'rice was the other program: oil only')
        # what the form sends: the previewed rice line deleted, the oil line created
        plan.with_user(self.planner).write({'program_id': kitchen.id, 'product_line_ids': [
            Command.delete(self._line(plan).id)] + self._sent(new)})
        self.assertEqual(plan.product_line_ids.product_id, self.oil)
        self.assertEqual(self._line(plan, self.oil).requested_qty, 8)

    def test_a_previewed_line_sent_back_unchanged_is_read_again(self):
        """Program chosen again (no change saved): the preview still saves."""
        self._use(self.rice, 30, 5)
        plan = self._plan()
        plan.with_user(self.planner).write({'product_line_ids': [Command.delete(self._line(plan).id), Command.create({
            'product_id': self.rice.id, 'used_qty': 30, 'suggested_qty': 30, 'requested_qty': 30,
            'from_trend': True})]})
        self.assertEqual(len(plan.product_line_ids), 1)
        self.assertEqual(self._line(plan).requested_qty, 30)

    def test_the_form_cannot_set_avg_used(self):
        plan = self._plan()
        plan.with_user(self.planner).write({'product_line_ids': [Command.create({
            'product_id': self.oil.id, 'used_qty': 99, 'suggested_qty': 5, 'requested_qty': 3, 'from_trend': True})]})
        oil = self._line(plan, self.oil)
        self.assertEqual((oil.used_qty, oil.requested_qty), (0, 3), 'Avg. Used is read by the server only')
        with self.assertRaises(UserError):
            oil.with_user(self.planner).used_qty = 99

    def test_a_later_plan_reads_the_periods_up_to_today(self):
        self._use(self.rice, 30, 5)
        self._use(self.rice, 60, 35)
        plan = self._plan(start=self.d(40))
        self.assertEqual(self._line(plan).used_qty, 45, 'the last 2 months up to today, not empty future weeks')
        self.assertIn(str(self.today), plan.trend_note)

    def test_cover_asks_for_more_periods(self):
        self._use(self.rice, 10, 5)
        self._stock(self.rice, self.wh_gulshan.lot_stock_id, 4)
        self.plan_setup.cover_periods = 2
        plan = self._plan()
        self.assertEqual(self._line(plan).suggested_qty, 16, '10 × 2 − 4')
        with self.assertRaises(ValidationError):
            self.plan_setup.cover_periods = 0
        self.plan_setup.with_user(self.head).cover_periods = 3
        plan.with_user(self.planner).action_refresh()
        self.assertEqual(self._line(plan).suggested_qty, 26, '10 × 3 − 4')

    def test_covered_by_stock_is_said(self):
        self._use(self.rice, 10, 5)
        self._stock(self.rice, self.wh_gulshan.lot_stock_id, 50)
        plan = self._plan()
        rice = self._line(plan)
        self.assertEqual((rice.suggested_qty, rice.status), (0, 'covered'))
        self.assertIn('Covered by stock: PL Rice', plan.fill_note)
        with self.assertRaisesRegex(UserError, 'Covered by stock'):
            plan.with_user(self.planner).action_submit()
        self._request(plan, 5)
        self.assertEqual(rice.status, 'request')
        self.assertFalse(plan.fill_note)

    def test_why_empty_names_the_types_missing_from_the_program(self):
        here = self.wh_gulshan.lot_stock_id
        mine, generic = self._type('PL Welfare Out'), self._type('PL Generic Delivery')
        program = self.env['planning.program'].create({'name': 'PL Aid', 'operation_type_ids': [(6, 0, mine.ids)]})
        self._stock(self.rice, here, 20)
        self._move(self.rice, here, self.customers, 20, 5, picking_type_id=generic.id)
        plan = self._plan(program_id=program.id)
        self.assertFalse(plan.product_line_ids)
        self.assertIn('none through the operation types of PL Aid', plan.fill_note)
        self.assertIn('PL Generic Delivery', plan.fill_note)
        with self.assertRaisesRegex(UserError, 'PL Generic Delivery'):
            plan.with_user(self.planner).action_submit()

    def test_why_empty_without_types_and_without_moves(self):
        here = self.wh_gulshan.lot_stock_id
        transit = self.env['stock.location'].create({'name': 'PL Transit', 'usage': 'transit'})
        generic = self._type('PL Generic Delivery')
        self._stock(self.rice, here, 20)
        self._move(self.rice, here, transit, 20, 5, picking_type_id=generic.id)
        plan = self._plan()
        self.assertIn('PL General has no Operation Types', plan.fill_note)
        self.assertIn('PL Generic Delivery', plan.fill_note)
        lahore = self._plan(warehouse=self.wh_lahore)
        self.assertIn('Nothing was ever moved', lahore.fill_note)

    def test_programs_warn_about_their_set_up(self):
        here = self.wh_gulshan.lot_stock_id
        generic = self._type('PL Generic Delivery')
        self._stock(self.rice, here, 20)
        self._move(self.rice, here, self.customers, 20, 5, picking_type_id=generic.id)
        self.assertIn('No Operation Types', self.general.setup_warning)
        self.general.invalidate_recordset(['unassigned_types'])
        self.assertIn('PL Generic Delivery', self.general.unassigned_types)
        self.assertIn(self.general, self.env['planning.program'].search([('operation_type_ids', '=', False)]))
        self.general.operation_type_ids = generic
        self.assertFalse(self.general.setup_warning)
        self.general.invalidate_recordset(['unassigned_types'])
        self.assertNotIn('PL Generic Delivery', self.general.unassigned_types or '')


@tagged('post_install', '-at_install')
class TestMigration(PlanningCase):

    def test_4_0_merges_overlapping_drafts_and_refills_them(self):
        """Before 4.0 a location had one plan per program: the drafts are
        merged, the typed quantities added up, then filled from the trend."""
        self._use(self.oil, 12, 3)
        Plan = self.env['monthly.planning'].with_context(planning_migration=True)
        vals = {'period': 'monthly', 'from_date': self.d(1), 'location_dest_id': self.wh_gulshan.lot_stock_id.id,
                'program_id': self.general.id}
        first, second = Plan.create(vals), Plan.create(vals)
        kitchen = self.env['planning.program'].create({'name': 'PL Kitchen'})
        own = Plan.create(dict(vals, program_id=kitchen.id))  # another program: kept apart
        Line = self.env['monthly.planning.product'].with_context(planning_sync=True)
        Line.create([{'plan_id': first.id, 'product_id': self.rice.id, 'requested_qty': 5, 'requested_edited': True},
                     {'plan_id': second.id, 'product_id': self.rice.id, 'requested_qty': 7, 'requested_edited': True},
                     {'plan_id': second.id, 'product_id': self.flour.id, 'requested_qty': 2,
                      'requested_edited': True}])
        _migration('17.0.4.0.0').migrate(self.env.cr, '17.0.3.3.0')
        self.assertFalse(second.exists())
        self.assertTrue(own.exists(), 'one plan per location and program')
        self.assertEqual(self._line(first).requested_qty, 12)
        self.assertEqual(self._line(first, self.flour).requested_qty, 2)
        self.assertEqual(self._line(first, self.oil).used_qty, 12, 'filled from the trend')

    def test_4_0_merges_open_consolidated_plans(self):
        a, b = self._plan(), self._plan(warehouse=self.wh_lahore)
        self._request(a, 1)
        self._request(b, 2)
        (a | b).with_user(self.planner).action_submit()
        # two consolidated plans of the same program and period (made by an older version)
        Plan = self.env['monthly.planning'].with_context(planning_migration=True, planning_sync=True)
        other = Plan.create(a._consolidated_vals())
        b.with_context(planning_sync=True).consolidated_id = other
        a.consolidated_id._rebuild_lines()
        other._rebuild_lines()
        _migration('17.0.4.0.0').migrate(self.env.cr, '17.0.3.3.0')
        self.assertEqual(a.consolidated_id, b.consolidated_id)
        self.assertEqual(self._line(a.consolidated_id).requested_qty, 3)

    def test_4_0_schedules_keep_their_programs(self):
        Schedule = self.env['planning.schedule']
        loc = self.wh_gulshan.lot_stock_id
        old = Schedule.create({'period': 'weekly', 'location_ids': [(6, 0, loc.ids)],
                               'program_ids': [(6, 0, self.general.ids)]})
        typed = Schedule.create({'period': 'weekly', 'location_ids': [(6, 0, loc.ids)],
                                 'program_ids': [(6, 0, self.general.ids)]})
        every = Schedule.create({'period': 'weekly', 'location_ids': [(6, 0, loc.ids)],
                                 'program_ids': [(6, 0, self.general.ids)]})
        every.program_ids = False  # before 4.0: no program meant every program
        old.name, typed.name = 'Weekly plan: Welfare', 'Gulshan every week'
        _migration('17.0.4.0.0').migrate(self.env.cr, '17.0.3.3.0')
        self.assertEqual(old.name, 'Weekly plan: PL General · %s' % loc.display_name)
        self.assertEqual(typed.name, 'Gulshan every week', 'a typed name is kept')
        self.assertEqual(every.program_ids, self.env['planning.program'].search([]))

    def test_4_2_gives_plans_their_program_back(self):
        Plan = self.env['monthly.planning'].with_context(planning_migration=True)
        welfare = self.env.ref('bn_planning.program_welfare')
        named = Plan.create({'period': 'monthly', 'from_date': self.d(1), 'name': 'Monthly plan · Welfare · X',
                             'location_dest_id': self.wh_gulshan.lot_stock_id.id})
        bare = Plan.create({'period': 'monthly', 'from_date': self.d(1), 'name': 'Monthly plan · X',
                            'location_dest_id': self.wh_lahore.lot_stock_id.id})
        _migration('17.0.4.2.0').migrate(self.env.cr, '17.0.4.1.0')
        self.assertEqual(named.program_id, welfare)
        self.assertFalse(bare.program_id)

    def test_4_0_pre_removes_the_program_line_job(self):
        _migration('17.0.4.0.0', 'pre').migrate(self.env.cr, '17.0.3.3.0')
        self.assertFalse(self.env.ref('bn_planning.ir_cron_planning_resync', raise_if_not_found=False))
        self.assertTrue(self.env.ref('bn_planning.ir_cron_planning_close'))
        self.assertTrue(self.env.ref('bn_planning.program_welfare'), 'the programs stay')

    def test_4_3_clears_program_ids_left_by_the_first_4_0(self):
        """The first 4.0 dropped the programs table with its foreign keys:
        plans kept ids pointing at nothing. They are cleared before the update
        and matched again by name after it."""
        welfare = self.env.ref('bn_planning.program_welfare')
        Plan = self.env['monthly.planning'].with_context(planning_migration=True)
        plan = Plan.create({'period': 'monthly', 'from_date': self.d(1), 'name': 'Monthly plan · Welfare · X',
                            'location_dest_id': self.wh_gulshan.lot_stock_id.id, 'program_id': self.general.id})
        self.env.flush_all()
        cr = self.env.cr
        cr.execute("""SELECT conname FROM pg_constraint WHERE conrelid = 'monthly_planning'::regclass
                      AND contype = 'f' AND conkey = ARRAY[(SELECT attnum FROM pg_attribute
                      WHERE attrelid = 'monthly_planning'::regclass AND attname = 'program_id')]""")
        cr.execute('ALTER TABLE monthly_planning DROP CONSTRAINT "%s"' % cr.fetchone()[0])
        cr.execute('UPDATE monthly_planning SET program_id = 987654 WHERE id = %s', (plan.id,))
        _migration('17.0.4.3.0', 'pre').migrate(cr, '17.0.4.0.0')
        cr.execute('SELECT program_id FROM monthly_planning WHERE id = %s', (plan.id,))
        self.assertIsNone(cr.fetchone()[0])
        plan.invalidate_recordset()
        _migration('17.0.4.2.0').migrate(cr, '17.0.4.0.0')
        _migration('17.0.4.3.0').migrate(cr, '17.0.4.0.0')
        self.assertEqual(plan.program_id, welfare)

    def test_4_3_puts_back_the_program_of_the_history(self):
        """Programs made again under other ids: a plan pointing at the wrong
        one gets the program its history (or its name) records."""
        kitchen = self.env['planning.program'].create({'name': 'PL Kitchen'})
        Plan = self.env['monthly.planning'].with_context(planning_migration=True)
        start = {'period': 'monthly', 'from_date': self.d(1)}
        tracked = Plan.create(dict(start, name='Gulshan plan', program_id=kitchen.id,
                                   location_dest_id=self.wh_gulshan.lot_stock_id.id))
        message = tracked.message_post(body='old change')
        self.env['mail.tracking.value'].sudo().create({
            'mail_message_id': message.id, 'field_id': False, 'old_value_char': '', 'new_value_char': 'PL General',
            'field_info': {'name': 'program_id', 'desc': 'Program', 'type': 'many2one', 'sequence': 100}})
        named = Plan.create(dict(start, name='Monthly plan · PL General · Lahore', program_id=kitchen.id,
                                 location_dest_id=self.wh_lahore.lot_stock_id.id))
        agreed = Plan.create(dict(start, name='Monthly plan · PL Kitchen · Johar', program_id=kitchen.id,
                                  location_dest_id=self.wh_johar.lot_stock_id.id))
        line = self.env['monthly.planning.product'].with_context(planning_sync=True).create(
            {'plan_id': agreed.id, 'product_id': self.rice.id, 'used_qty': 4, 'suggested_qty': 4, 'requested_qty': 4})
        _migration('17.0.4.3.0').migrate(self.env.cr, '17.0.4.2.0')
        self.assertEqual(tracked.program_id, self.general, 'from its history')
        self.assertEqual(named.program_id, self.general, 'from its name')
        self.assertEqual(agreed.program_id, kitchen, 'its name agrees: kept')
        line.invalidate_recordset(['from_trend'])
        self.assertTrue(line.from_trend, 'filled from Avg. Used, not typed')


class TestReadOnlyRoles(PlanningCase):

    def _role(self, login, group):
        """A planning role without Inventory rights (Audit, Finance Approver)."""
        return self.env['res.users'].create({'name': login, 'login': login, 'all_nodes': True, 'groups_id': [(6, 0, [
            self.env.ref('base.group_user').id, self.env.ref('bn_planning.group_planning_root').id,
            self.env.ref('bn_planning.%s' % group).id])]})

    def test_audit_and_finance_open_a_plan(self):
        """Why Nothing Is Suggested reads the plan's program: Audit and Finance
        read programs too; the transfer moves are only for Inventory users."""
        plan = self._plan()
        self._line(plan)
        form = self.env['monthly.planning'].get_views([(False, 'form')])['views']['form']
        self.assertTrue(form)
        for group in ('group_planning_audit', 'group_planning_finance'):
            user = self._role('pl_ro_%s' % group, group)
            self.env.invalidate_all()
            as_user = plan.with_user(user)
            as_user.read(['fill_note', 'program_id'])
            self.assertTrue(as_user.program_id.with_user(user).name)
            as_user.product_line_ids.read(['transferred_qty', 'received_qty'])
            self.assertNotIn('move_ids', self.env['monthly.planning.product'].with_user(user).fields_get())


class TestStaleCronAction(PlanningCase):

    def test_stale_transfer_action_is_removed(self):
        """4.4 removes the server action of the monthly transfer cron removed in 3.0
        (it called a method that no longer exists)."""
        xmlid = 'bn_planning.ir_cron_monthly_planning_internal_transfer_ir_actions_server'
        action = self.env['ir.actions.server'].create({
            'name': 'Monthly Planning: Auto Internal Transfers', 'model_id': self.env.ref('bn_planning.model_monthly_planning').id,
            'state': 'code', 'code': 'model._cron_generate_internal_transfers()'})
        self.env['ir.model.data'].search([('module', '=', 'bn_planning'),
                                         ('name', '=', xmlid.split('.')[1])]).unlink()
        self.env['ir.model.data'].create({'module': 'bn_planning', 'name': xmlid.split('.')[1],
                                          'model': 'ir.actions.server', 'res_id': action.id, 'noupdate': True})
        module = _migration('17.0.4.4.0')
        self.assertEqual(module.remove_stale_actions(self.env), 1)
        self.assertFalse(action.exists())
        self.assertFalse(self.env.ref(xmlid, raise_if_not_found=False))
        self.assertEqual(module.remove_stale_actions(self.env), 0, 'nothing left the second time')


@tagged('post_install', '-at_install')
class TestNarrowAccess(PlanningCase):
    """Users who cannot read the central store's location, nor the plan's
    products (outside their Allowed Product Categories), still transfer and
    order what their plans approved."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env, ref = cls.env, cls.env.ref
        other = env['product.category'].create({'name': 'PL Not The Plan Products'})
        base = [ref('base.group_user').id, ref('stock.group_stock_user').id, ref('bn_planning.group_planning_root').id]
        Users = env['res.users'].with_context(no_reset_password=True)
        cls.narrow_branch = Users.create({
            'name': 'pl_narrow_branch', 'login': 'pl_narrow_branch', 'email': 'pl_narrow_branch@example.com', 'all_nodes': False,
            'allowed_node_ids': [(6, 0, cls.gulshan.ids)], 'allowed_product_category_ids': [(6, 0, other.ids)],
            'groups_id': [(6, 0, base + [ref('bn_planning.group_planning_user').id])]})
        cls.narrow_buyer = Users.create({
            'name': 'pl_narrow_buyer', 'login': 'pl_narrow_buyer', 'email': 'pl_narrow_buyer@example.com', 'all_nodes': True,
            'allowed_product_category_ids': [(6, 0, other.ids)],
            'groups_id': [(6, 0, base + [ref('bn_planning.group_planning_manager').id,
                                         ref('purchase.group_purchase_user').id])]})

    def test_branch_user_transfers_from_a_store_and_products_it_cannot_read(self):
        with self.assertRaises(AccessError):
            self.store.with_user(self.narrow_branch).read(['name'])
        with self.assertRaises(AccessError):
            self.rice.with_user(self.narrow_branch).read(['name'])
        self._stock(self.rice, self.store, 100)
        cons, plans = self._approved([(self.wh_gulshan, 50)])
        # nothing read beforehand may hide the user's real access
        self.env.invalidate_all()
        line = self._line(plans).with_user(self.narrow_branch)
        with self.assertRaisesRegex(ValidationError, 'at most 50'):
            line.transfer_qty = 60
        line.transfer_qty = 20
        plans.with_user(self.narrow_branch).action_transfer()
        picking = line.sudo().move_ids.picking_id
        self.assertEqual((picking.location_id, picking.location_dest_id), (self.store, self.wh_gulshan.lot_stock_id))
        self.assertEqual((line.transferred_qty, line.remaining_qty), (20, 30))
        line.transfer_qty = 30
        plans.with_user(self.narrow_branch).action_transfer()
        self.assertEqual((plans.state, cons.state), ('done', 'done'))

    def test_purchase_requisition_of_products_outside_the_categories(self):
        self._stock(self.rice, self.store, 100)
        cons, plans = self._approved([(self.wh_gulshan, 300)])
        self.env.invalidate_all()
        cons = cons.with_user(self.narrow_buyer)
        wizard = self.env['monthly.planning.pr.wizard'].with_user(self.narrow_buyer).with_context(
            cons.action_shortfall()['context']).create({})
        self.assertEqual((wizard.line_ids.need_qty, wizard.line_ids.order_qty), (200, 200))
        wizard.action_confirm()
        requisition = self._line(cons).sudo().purchase_requisition_ids
        self.assertEqual(requisition.line_ids.mapped('product_qty'), [200])


@tagged('post_install', '-at_install')
class TestConfirmNeedsProgram(PlanningCase):

    def test_plan_without_program_cannot_be_confirmed(self):
        """A plan made before programs existed (no Program) asks for one on
        Confirm instead of making a consolidated plan without a program."""
        plan = self._plan()
        self._request(plan, 10)
        self.env.flush_all()
        self.env.cr.execute('UPDATE monthly_planning SET program_id = NULL WHERE id = %s', (plan.id,))
        plan.invalidate_recordset()
        with self.assertRaisesRegex(ValidationError, 'Program'):
            plan.with_user(self.planner).action_submit()
        self.assertEqual(plan.state, 'draft')
        self.assertFalse(self.env['monthly.planning'].search([('plan_kind', '=', 'consolidated'),
                                                               ('program_id', '=', False), ('legacy', '=', False)]))


@tagged('post_install', '-at_install')
class TestPlanningSetupMigration(PlanningCase):

    def test_4_5_moves_the_company_values_and_drops_the_central_store(self):
        """4.5: the planning columns of the company go to the Planning Setup
        (values it refuses keep the default), then are dropped; the Central
        Store is not carried anywhere; waiting plans without a source are
        listed."""
        cr = self.env.cr
        other = self.env['res.company'].create({'name': 'PL Migrated Company'})
        cr.execute("""ALTER TABLE res_company ADD COLUMN planning_trend_periods integer,
                      ADD COLUMN planning_trend_adjust double precision,
                      ADD COLUMN planning_cover_periods integer,
                      ADD COLUMN planning_source_location_id integer""")
        cr.execute("""UPDATE res_company SET planning_trend_periods = 6, planning_trend_adjust = 12.5,
                      planning_cover_periods = 1, planning_source_location_id = %s WHERE id = %s""",
                   (self.store.id, self.env.company.id))
        cr.execute("""UPDATE res_company SET planning_trend_periods = 40, planning_cover_periods = 2
                      WHERE id = %s""", (other.id,))
        plan = self._plan()
        self._request(plan, 5)
        plan.with_user(self.planner).action_submit()
        module = _migration('17.0.4.5.0')
        self.assertEqual(module.move_to_setup(self.env), 2)
        Setup = self.env['planning.setup']
        Setup.invalidate_model()
        mine = Setup._for_company()
        self.assertEqual((mine.trend_periods, mine.trend_adjust, mine.cover_periods), (6, 12.5, 1))
        theirs = Setup._for_company(other)
        self.assertEqual((theirs.trend_periods, theirs.cover_periods), (3, 2), '40 periods refused: default kept')
        cr.execute("""SELECT column_name FROM information_schema.columns
                      WHERE table_name = 'res_company' AND column_name LIKE %s""", ('planning\\_%',))
        self.assertFalse(cr.fetchall(), 'the company columns are dropped')
        # 5.0: no Source Location any more, nothing to report
        self.assertFalse(module.report_missing_sources(self.env))
        self.assertEqual(module.move_to_setup(self.env), 0, 'nothing to move the second time')


@tagged('post_install', '-at_install')
class TestCustomRange(PlanningCase):

    def test_custom_end_date_trend_and_copy(self):
        """A Custom period: the End Date is typed; Avg. Used is read from the
        earlier periods of the same number of days; the next plan keeps it."""
        self._use(self.rice, 10, 3)
        self._use(self.rice, 20, 12)
        plan = self._plan(period='custom', start=self.d(1), to_date=self.d(10))
        self.assertEqual((plan.to_date, plan._days()), (self.d(10), 10))
        start, end = plan._trend_windows()[0]
        self.assertEqual(((end - start).days + 1, end), (10, self.d(0)), 'periods of 10 days up to today')
        self.assertIn('10 days', plan.trend_note)
        self.assertEqual(self._line(plan).used_qty, 15, '(10 + 20) / 2: the location started 12 days ago')
        with self.assertRaisesRegex(ValidationError, 'before its Start Date'):
            plan.with_user(self.planner).to_date = self.d(0)
        plan.with_user(self.planner).to_date = self.d(5)
        self.assertEqual(plan._days(), 5)
        action = plan.with_user(self.planner).action_copy_next()
        nxt = self.env['monthly.planning'].browse(action['res_id'])
        self.assertEqual((nxt.period, nxt.from_date, nxt.to_date), ('custom', self.d(6), self.d(10)))
        # the other periods still compute it
        monthly = self._plan(warehouse=self.wh_lahore, start=self.d(1))
        self.assertEqual(monthly.to_date, period_end('monthly', self.d(1)))
        self.assertNotIn('custom', dict(self.env['planning.schedule']._fields['period'].selection),
                         'a schedule repeats a fixed period')

    def test_custom_overlap_refused(self):
        self._plan(period='custom', start=self.d(1), to_date=self.d(20))
        with self.assertRaisesRegex(ValidationError, 'already has'):
            self._plan(period='weekly', start=self.d(10))


@tagged('post_install', '-at_install')
class TestLocationPlanApp(PlanningCase):

    def _visible_roots(self, user):
        menus = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
        ref = self.env.ref
        return {name for name, xmlid in (('location', 'bn_planning.location_plan_root_menu'),
                                         ('planning', 'bn_planning.planning_root_menu'),
                                         ('location_plans', 'bn_planning.menu_monthly_planning'),
                                         ('consolidated', 'bn_planning.menu_consolidated_planning'))
                if ref(xmlid).id in menus}

    def test_location_staff_see_only_their_app(self):
        ref = self.env.ref
        location_root = ref('bn_planning.group_location_plan_root')
        self.assertEqual(ref('bn_planning.group_planning_user').category_id,
                         ref('bn_planning.module_category_location_plan'))
        self.assertEqual(ref('bn_planning.menu_monthly_planning').parent_id,
                         ref('bn_planning.location_plan_root_menu'))
        self.planner.groups_id = [(4, location_root.id)]
        self.assertEqual(self._visible_roots(self.planner), {'location', 'location_plans'},
                         'no Planning app, no Consolidated Plans')
        self.head.groups_id = [(4, location_root.id)]
        self.assertEqual(self._visible_roots(self.head), {'location', 'planning', 'location_plans', 'consolidated'})
        self.assertEqual(self._visible_roots(self.hod) & {'planning', 'consolidated'}, {'planning', 'consolidated'})

    def test_consolidated_list_has_the_button_and_labels(self):
        action = self.env.ref('bn_planning.action_consolidated_planning')
        tree = action.view_ids.filtered(lambda v: v.view_mode == 'tree').view_id
        arch = self.env['monthly.planning'].with_user(self.head).get_view(tree.id, 'tree')['arch']
        self.assertIn('action_consolidate', arch)
        self.assertNotIn('source_location_id', arch)
        Line = self.env['monthly.planning.product']
        self.assertEqual((Line._fields['transfer_qty'].string, Line._fields['transferred_qty'].string),
                         ('Demand Qty', 'Delivered'))
        form = self.env['monthly.planning'].get_view(self.env.ref('bn_planning.view_monthly_planning_form').id)['arch']
        for name in ('used_qty', 'on_hand_qty', 'suggested_qty', 'received_qty'):
            self.assertRegex(form, r'name="%s" optional="hide"' % name, name)

    def test_migration_gives_the_location_plan_menu(self):
        location_root = self.env.ref('bn_planning.group_location_plan_root')
        self.assertNotIn(self.planner, location_root.users)
        _migration('17.0.5.0.0').migrate(self.env.cr, '17.0.4.5.0')
        self.assertIn(self.planner, location_root.users)
        self.assertNotIn(self.auditor, location_root.users, 'only the location plan users')

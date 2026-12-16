import logging
from collections import defaultdict
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_is_zero, float_round

from .planning_line import COUNTED, PERIOD_RANK
from .planning_program import MODES, PERIODS

_logger = logging.getLogger(__name__)

MANAGER = 'bn_planning.group_planning_manager'
HOD = 'bn_planning.group_planning_hod'
USER = 'bn_planning.group_planning_user'
# what may still change on a plan past Draft (steps, links)
LOCKED_WRITABLE = {'state', 'first_approved_by_id', 'first_approved_on', 'approved_by_id', 'approved_on',
                   'submitted_by_id', 'consolidated_id', 'closed_on', 'message_main_attachment_id',
                   'activity_ids', 'name'}
# the steps before the HOD decides: a location plan can still leave the consolidated plan
OPEN_STEPS = ('submitted', 'manager')
# how many earlier plans the history forecast averages
HISTORY_PLANS = 3


def period_end(period, start):
    """Last day of a plan of ``period`` starting on ``start``: daily = the same
    day, weekly = start + 6 days, monthly = the same day next month − 1 day (a
    shorter next month clips that day to its last day first: 31 Jan → 27 Feb)."""
    if not start:
        return False
    if period == 'daily':
        return start
    if period == 'weekly':
        return start + timedelta(days=6)
    return start + relativedelta(months=1) - timedelta(days=1)


class MonthlyPlanning(models.Model):
    """A plan of goods.

    Location Plan: one Branch / Site location, one program, one period. Its
    product lines are filled from the forecast; the location types what it
    requests and confirms. Consolidated Plan: one per program, period and
    start date; every confirmed location plan joins it. The Manager approves
    it, the HOD sets the approved quantity per product, shared back to the
    location plans in proportion; then the quantities are locked and the
    locations transfer up to their approved quantity.

    Money is not planned here: cash program lines are in the Cash Forecast
    only."""
    _name = 'monthly.planning'
    _description = 'Plan'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'from_date desc, id desc'

    name = fields.Char(string='Name', tracking=True, copy=False,
                       help='Proposed from the period, start date, program and Branch / Site when left empty.')
    legacy = fields.Boolean('Old Plan', readonly=True, copy=False,
                            help='A plan made before location and consolidated plans: kept to read.')
    plan_kind = fields.Selection([('location', 'Location Plan'), ('consolidated', 'Consolidated Plan')],
                                 string='Plan Kind', required=True, default='location', readonly=True, index=True,
                                 tracking=True)
    period = fields.Selection(PERIODS, string='Period', required=True, default='monthly', tracking=True)
    planning_mode = fields.Selection(
        MODES, string='Planning Mode', readonly=True, copy=False, tracking=True,
        help="The program's planning mode the forecast of this plan was made with (taken again when a Draft "
             "plan is refreshed).")
    program_planning_mode = fields.Selection(related='program_id.planning_mode', string='Program Planning Mode')
    program_how_it_works = fields.Text(related='program_id.how_it_works', string='How this program is planned')
    from_date = fields.Date(string='Start Date', required=True, tracking=True,
                            default=lambda self: fields.Date.context_today(self) + timedelta(days=1))
    to_date = fields.Date(string='End Date', compute='_compute_to_date', store=True, readonly=True, tracking=True,
                          help='Computed from the period and start date.')
    warehouse_id = fields.Many2one('stock.warehouse', string='Warehouse', tracking=True,
                                   compute='_compute_warehouse_id', store=True, readonly=True,
                                   help="Location Plan: the warehouse of its Location (its transfers use this "
                                        "warehouse's operation types). Consolidated Plan: the warehouse the goods "
                                        "are sent from.")
    program_id = fields.Many2one('planning.program', string='Program', tracking=True, index=True,
                                 help='The program this plan is for.')
    planning_type_id = fields.Many2one('planning.type', string='Planning Type', tracking=True,
                                       help='Old plans: the programs they covered.')
    program_ids = fields.Many2many('planning.program', 'monthly_planning_program_rel', 'plan_id', 'program_id',
                                   string='Programs', tracking=True,
                                   help='The programs whose lines join this plan (its Program).')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Confirmed'),
        ('manager', 'Manager Approved'),
        ('approved', 'Approved'),
        ('done', 'Done'),
        ('closed', 'Closed'),
    ], string='Status', default='draft', required=True, tracking=True, copy=False, index=True,
        help='Location Plan: Draft → Confirmed (in the consolidated plan) → Approved (HOD) → Done (all '
             'transferred). Consolidated Plan: Confirmed (waiting for the Manager) → Manager Approved (waiting '
             'for the HOD) → Approved → Done.')

    product_line_ids = fields.One2many('monthly.planning.product', 'plan_id', string='Products')
    line_ids = fields.One2many('planning.line', 'plan_id', string='Lines')
    manual_line_ids = fields.One2many('planning.line', 'plan_id', string='Manual Lines (old)',
                                      domain=[('is_auto', '=', False)])
    auto_line_ids = fields.One2many('planning.line', 'plan_id', string='Program Lines',
                                    domain=[('is_auto', '=', True)])
    child_plan_ids = fields.Many2many('monthly.planning', compute='_compute_child_plan_ids',
                                      string='Shorter Plans Inside',
                                      help='The daily and weekly plans of the same Branch / Site inside this one: '
                                           'their lines are counted there, not here.')

    consolidated_id = fields.Many2one('monthly.planning', string='Consolidated Plan', readonly=True, copy=False,
                                      index='btree_not_null', ondelete='set null',
                                      domain=[('plan_kind', '=', 'consolidated')])
    location_plan_ids = fields.One2many('monthly.planning', 'consolidated_id', string='Location Plans',
                                        readonly=True)
    location_plan_count = fields.Integer(compute='_compute_location_plans')
    waiting_plan_ids = fields.Many2many('monthly.planning', compute='_compute_location_plans',
                                        string='Not Confirmed Yet',
                                        help='Location plans of this program and period still in Draft: '
                                             'they join once confirmed.')
    picking_count = fields.Integer('Transfers', compute='_compute_picking_count')

    location_dest_id = fields.Many2one('stock.location', string='Location',
                                       domain="[('usage', '=', 'internal')]",
                                       help="Location Plan: the location it plans for. Its goods go there, its stock "
                                            "on hand is read there, and the plan's Branch / Site and warehouse are "
                                            "this location's.")
    source_location_id = fields.Many2one('stock.location', string='Source Location',
                                         domain="[('usage', '=', 'internal')]",
                                         help='Consolidated Plan: where the goods are sent from (central store).')

    created_by = fields.Many2one('res.users', string='Created By', default=lambda self: self.env.user,
                                 readonly=True, copy=False)
    submitted_by_id = fields.Many2one('res.users', string='Confirmed By', readonly=True, copy=False)
    first_approved_by_id = fields.Many2one('res.users', string='Manager Approval', readonly=True, copy=False)
    first_approved_on = fields.Datetime('Manager Approved On', readonly=True, copy=False)
    approved_by_id = fields.Many2one('res.users', string='HOD Approval', readonly=True, copy=False)
    approved_on = fields.Datetime(string='HOD Approved On', readonly=True, copy=False)
    closed_on = fields.Date(readonly=True, copy=False)

    line_count = fields.Integer(compute='_compute_totals')
    tentative_count = fields.Integer('Tentative Lines', compute='_compute_totals')
    overdue_count = fields.Integer('Overdue Lines', compute='_compute_totals')
    planned_amount = fields.Float('Planned (frozen)', compute='_compute_totals')
    current_amount = fields.Float('Current', compute='_compute_totals')
    variance_amount = fields.Float('Variance', compute='_compute_totals')
    done_amount = fields.Float('Actual (Done)', compute='_compute_totals')
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id, readonly=True)

    # ── warehouse ──────────────────────────────────────────────────────────
    @api.depends('location_dest_id', 'plan_kind', 'legacy')
    def _compute_warehouse_id(self):
        """A location plan: the warehouse of its Location (its transfers use
        that warehouse's operation types). A consolidated plan and an old plan
        keep the one they were given."""
        for plan in self:
            if plan.plan_kind == 'location' and not plan.legacy and plan.location_dest_id:
                plan.warehouse_id = plan.location_dest_id.warehouse_id
            else:
                plan.warehouse_id = plan.warehouse_id

    @api.depends('period', 'from_date')
    def _compute_to_date(self):
        for plan in self:
            plan.to_date = period_end(plan.period, plan.from_date)

    @api.onchange('program_id')
    def _onchange_program_id(self):
        if self.program_id and self.state == 'draft' and not self._origin.id:
            self.period = self.program_id.default_period

    @api.constrains('period', 'program_id', 'plan_kind', 'state')
    def _check_period_allowed(self):
        """A location plan is made only on a period its program allows (checked
        while Draft: a plan confirmed before a change keeps its period)."""
        if self.env.context.get('planning_migration'):
            return
        for plan in self.filtered(lambda p: p.plan_kind == 'location' and not p.legacy and p.program_id
                                  and p.state == 'draft'):
            if plan.period not in plan.program_id._allowed_periods():
                raise ValidationError(_('%(program)s is planned %(allowed)s only: a %(period)s plan is not '
                                        'allowed (Configuration › Planning Setup).', program=plan.program_id.name,
                                        allowed=plan.program_id._allowed_period_names(),
                                        period=dict(PERIODS)[plan.period].lower()))

    @api.depends('node_id', 'from_date', 'to_date', 'period', 'plan_kind')
    def _compute_child_plan_ids(self):
        for plan in self:
            if (plan.plan_kind != 'location' or not plan.node_id or not plan.from_date or not plan.to_date
                    or plan.period == 'daily'):
                plan.child_plan_ids = False
                continue
            shorter = [p for p, rank in PERIOD_RANK.items() if rank < PERIOD_RANK[plan.period]]
            plan.child_plan_ids = self.search([
                ('id', '!=', plan._origin.id or 0), ('node_id', '=', plan.node_id.id), ('period', 'in', shorter),
                ('plan_kind', '=', 'location'), ('from_date', '>=', plan.from_date), ('to_date', '<=', plan.to_date)])

    @api.depends('state', 'line_ids.status', 'line_ids.amount', 'line_ids.planned_amount', 'line_ids.date')
    def _compute_totals(self):
        today = fields.Date.context_today(self)
        for plan in self:
            lines = plan.line_ids
            counted = lines.filtered(lambda l: l.status in COUNTED)
            plan.line_count = len(lines)
            plan.tentative_count = len(lines.filtered(lambda l: l.status == 'tentative'))
            plan.overdue_count = len(lines.filtered(lambda l: l.status == 'planned' and l.date < today))
            plan.planned_amount = sum(lines.mapped('planned_amount'))
            plan.current_amount = sum(counted.mapped('amount'))
            plan.variance_amount = (plan.current_amount - plan.planned_amount
                                    if plan.state in ('approved', 'done', 'closed') else 0.0)
            plan.done_amount = sum(lines.mapped('done_amount'))

    @api.depends('location_plan_ids', 'program_id', 'period', 'from_date', 'plan_kind')
    def _compute_location_plans(self):
        for plan in self:
            plan.location_plan_count = len(plan.location_plan_ids)
            if plan.plan_kind != 'consolidated' or not plan.program_id:
                plan.waiting_plan_ids = False
                continue
            plan.waiting_plan_ids = self.sudo().search([
                ('plan_kind', '=', 'location'), ('program_id', '=', plan.program_id.id),
                ('period', '=', plan.period), ('from_date', '=', plan.from_date), ('state', '=', 'draft')])

    def _compute_picking_count(self):
        for plan in self:
            plan.picking_count = len(plan._pickings())

    def _pickings(self):
        self.ensure_one()
        plans = self.location_plan_ids if self.plan_kind == 'consolidated' else self
        return plans.sudo().product_line_ids.move_ids.picking_id

    def _compute_display_name(self):
        for plan in self:
            plan.display_name = plan.name or plan._default_name()

    def _default_name(self):
        self.ensure_one()
        label = dict(self._fields['period'].selection).get(self.period, '')
        start = self.from_date.strftime('%d %b %Y') if self.from_date else ''
        if self.plan_kind == 'consolidated':
            parts = (_('Consolidated'), label.lower(), _('plan'), start, '·', self.program_id.name or '')
        else:
            node = self.node_id.name or self.warehouse_id.name or ''
            parts = (label, _('plan'), start, '·' if node else '', node,
                     '·' if self.program_id else '', self.program_id.name or '')
        return ' '.join(part for part in parts if part)

    def _stock_location(self):
        """Where the stock of the plan is read: the location of a location
        plan, the source of a consolidated plan."""
        self.ensure_one()
        if self.plan_kind == 'consolidated':
            return self.source_location_id or self.warehouse_id.lot_stock_id
        return self.location_dest_id or self.warehouse_id.lot_stock_id

    # ── checks ─────────────────────────────────────────────────────────────
    @api.constrains('node_id', 'location_dest_id', 'plan_kind')
    def _check_node(self):
        if self.env.context.get('planning_migration'):
            return
        for plan in self.filtered(lambda p: p.plan_kind == 'location' and not p.legacy):
            if not plan.location_dest_id:
                raise ValidationError(_('Choose the Location of the plan.'))
            if not plan.node_id:
                raise ValidationError(_(
                    'The location %s has no Branch / Site: set the Branch / Site of its warehouse (or tag the '
                    'location) first.', plan.location_dest_id.display_name))

    @api.constrains('program_id', 'plan_kind', 'state')
    def _check_program(self):
        if self.env.context.get('planning_migration'):
            return
        for plan in self:
            if not plan.program_id and not plan.legacy:
                raise ValidationError(_('Choose the program of the plan.'))

    @api.constrains('period', 'from_date', 'node_id', 'program_id', 'state', 'plan_kind')
    def _check_overlap(self):
        # old plans overlapping each other are kept as they are by the upgrade
        if self.env.context.get('planning_migration'):
            return
        for plan in self.filtered(lambda p: p.plan_kind == 'location' and not p.legacy):
            others = self.sudo().search([
                ('id', '!=', plan.id), ('plan_kind', '=', 'location'), ('legacy', '=', False),
                ('node_id', '=', plan.node_id.id),
                ('period', '=', plan.period), ('from_date', '<=', plan.to_date), ('to_date', '>=', plan.from_date)])
            others = others.filtered(lambda o: not plan.program_ids or not o.program_ids
                                     or plan.program_ids & o.program_ids)
            if others:
                raise ValidationError(_(
                    '%(branch)s already has a %(period)s plan of this program on these days: %(plans)s. Plans of '
                    'the same period cannot overlap (a week inside a month can).',
                    branch=plan.node_id.display_name,
                    period=dict(self._fields['period'].selection)[plan.period].lower(),
                    plans=', '.join('%s (%s → %s)' % (o.display_name, o.from_date, o.to_date) for o in others)))
        for plan in self.filtered(lambda p: p.plan_kind == 'consolidated'):
            if self.sudo().search_count([('id', '!=', plan.id), ('plan_kind', '=', 'consolidated'),
                                         ('program_id', '=', plan.program_id.id), ('period', '=', plan.period),
                                         ('from_date', '=', plan.from_date)]):
                raise ValidationError(_('There is one consolidated plan per program, period and start date.'))

    @api.constrains('from_date')
    def _check_no_backdate(self):
        if self.env.context.get('planning_migration'):
            return
        today = fields.Date.context_today(self)
        for plan in self:
            if plan.plan_kind == 'location' and plan.state == 'draft' and plan.from_date and plan.to_date < today:
                raise ValidationError(_('A plan cannot end in the past (%s).', plan.to_date))

    # ── CRUD ───────────────────────────────────────────────────────────────
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            warehouse = self.env['stock.warehouse'].browse(vals.get('warehouse_id'))
            if warehouse and vals.get('plan_kind') == 'consolidated':
                vals.setdefault('source_location_id', warehouse.lot_stock_id.id)
                vals.setdefault('location_dest_id', warehouse.lot_stock_id.id)
            elif warehouse:
                # a location plan given only a warehouse (imports, old callers): its stock location
                vals.setdefault('location_dest_id', warehouse.lot_stock_id.id)
            if vals.get('program_id'):
                vals['program_ids'] = [(6, 0, [vals['program_id']])]
        plans = super().create(vals_list)
        for plan in plans.filtered(lambda p: not p.name):
            plan.name = plan._default_name()
        if not self.env.context.get('planning_migration'):
            plans._collect_lines()
            plans.filtered(lambda p: p.plan_kind == 'location' and p.program_id
                           and not self.env.context.get('planning_no_forecast'))._fill_forecast()
        return plans

    def write(self, vals):
        if not self.env.context.get('planning_sync') and not self.env.context.get('planning_migration'):
            keys = set(vals)
            for plan in self:
                if plan.state == 'closed' and keys - {'message_main_attachment_id', 'activity_ids'}:
                    raise UserError(_('The plan %s is closed: it is read-only.', plan.display_name))
                # the product lines check who may change what themselves
                allowed = set(LOCKED_WRITABLE) | {'product_line_ids'}
                if plan.plan_kind == 'consolidated':
                    if plan.state in OPEN_STEPS:
                        allowed.add('source_location_id')
                    if keys - allowed:
                        raise UserError(_('%s follows its location plans: change them there.', plan.display_name))
                elif plan.state != 'draft' and keys - allowed:
                    raise UserError(_('The plan %s is confirmed: it is changed in Draft only (a Planning Manager '
                                      'sends it back).', plan.display_name))
        if vals.get('program_id'):
            vals['program_ids'] = [(6, 0, [vals['program_id']])]
        moved = set(vals) & {'period', 'from_date', 'location_dest_id', 'warehouse_id', 'program_id', 'program_ids'}
        res = super().write(vals)
        if moved and not self.env.context.get('planning_migration'):
            self._collect_lines(reassign_own=True)
            self.filtered(lambda p: p.plan_kind == 'location' and p.state == 'draft'
                          and p.program_id)._fill_forecast(refresh=True)
        return res

    def unlink(self):
        if not self.env.context.get('planning_sync'):
            for plan in self:
                if plan.plan_kind == 'consolidated':
                    raise UserError(_('A consolidated plan goes away when its location plans are sent back.'))
                if plan.state != 'draft':
                    raise UserError(_('Only a Draft plan can be deleted: %s is not.', plan.display_name))
        Line = self.env['planning.line'].sudo().with_context(planning_sync=True, active_test=False)
        auto = Line.search([('plan_id', 'in', self.ids), ('is_auto', '=', True)])
        Line.search([('plan_id', 'in', self.ids), ('is_auto', '=', False)]).unlink()
        res = super().unlink()
        auto.exists()._assign_plans()
        return res

    def copy(self, default=None):
        raise UserError(_('Use "Copy to Next Period" to start the next plan.'))

    # ── program lines ──────────────────────────────────────────────────────
    def _collect_lines(self, reassign_own=False):
        """The automatic goods lines this location plan covers join it
        (unassigned ones, and those of a longer plan not yet approved); with
        reassign_own, its own lines no longer covered move to their right plan."""
        Line = self.env['planning.line'].sudo().with_context(active_test=False)
        for plan in self:
            if plan.state == 'closed' or not plan.node_id or plan.plan_kind != 'location' or plan.legacy:
                continue
            domain = [('is_auto', '=', True), ('node_id', '=', plan.node_id.id), ('kind', '=', 'goods'),
                      ('date', '>=', plan.from_date), ('date', '<=', plan.to_date)]
            if plan.program_ids:
                domain.append(('program_id', 'in', plan.program_ids.ids))
            lines = Line.search(domain)
            if reassign_own:
                lines |= Line.search([('plan_id', '=', plan.id), ('is_auto', '=', True)])
            lines._assign_plans()

    def action_refresh(self):
        """Re-check the program lines of this plan's Branch / Site, then the
        forecast (a Draft location plan)."""
        for plan in self:
            if plan.plan_kind != 'location':
                continue
            self.env['planning.line']._resync(node=plan.node_id)
            plan._collect_lines(reassign_own=True)
            if plan.state == 'draft' and plan.program_id:
                plan._fill_forecast(refresh=True)
        return True

    # ── forecast ───────────────────────────────────────────────────────────
    def _forecast(self):
        """{product: {committed, pending, carried, history}} of this location
        plan, by its program's planning mode:
        - Automatic: the goods lines of its program, Branch / Site and period;
        - Manual: the average transferred in its last plans;
        - Both: the program lines, and the average of the last plans for the
          products without program lines."""
        self.ensure_one()
        mode = self.program_id.planning_mode or 'manual'
        result = defaultdict(lambda: dict.fromkeys(('committed', 'pending', 'carried', 'history'), 0.0))
        if mode in ('auto', 'both'):
            Line = self.env['planning.line'].sudo()
            base = [('program_id', '=', self.program_id.id), ('node_id', '=', self.node_id.id),
                    ('kind', '=', 'goods'), ('product_id', '!=', False), ('direction', '=', 'out')]
            parts = {
                'committed': [('status', '=', 'planned'), ('date', '>=', self.from_date),
                              ('date', '<=', self.to_date)],
                'pending': [('status', '=', 'tentative'), ('date', '>=', self.from_date),
                            ('date', '<=', self.to_date)],
                'carried': [('status', '=', 'planned'), ('date', '<', self.from_date)],
            }
            for key, domain in parts.items():
                for product, quantity in Line._read_group(base + domain, ['product_id'], ['quantity:sum']):
                    result[product][key] += quantity
        if mode in ('manual', 'both'):
            from_records = set(result)
            for product, average in self._history().items():
                if product not in from_records:
                    result[product]['history'] = average
        return result

    def _history(self):
        """{product: average transferred} over the last plans of the same
        program, Branch / Site and period."""
        self.ensure_one()
        earlier = self.sudo().search([
            ('plan_kind', '=', 'location'), ('program_id', '=', self.program_id.id),
            ('node_id', '=', self.node_id.id), ('period', '=', self.period),
            ('from_date', '<', self.from_date), ('state', 'in', ('approved', 'done', 'closed')),
            ('id', '!=', self._origin.id or 0)], order='from_date desc', limit=HISTORY_PLANS)
        if not earlier:
            return {}
        totals = defaultdict(float)
        for line in earlier.product_line_ids:
            totals[line.product_id] += line.transferred_qty
        result = {}
        for product, total in totals.items():
            rounding = product.uom_id.rounding or 0.01
            result[product] = float_round(total / len(earlier), precision_rounding=rounding)
        return result

    def _fill_forecast(self, refresh=False):
        """Fill the product lines from the forecast: new products get a line,
        the forecast columns are updated, Requested Qty starts at Suggested
        (Forecast − On Hand) unless the user typed it. Lines no longer in the
        forecast and never typed are removed."""
        Product = self.env['monthly.planning.product'].with_context(planning_sync=True)
        for plan in self:
            if plan.plan_kind != 'location' or plan.state != 'draft' or not plan.program_id:
                continue
            if plan.planning_mode != plan.program_id.planning_mode:
                plan.with_context(planning_sync=True).planning_mode = plan.program_id.planning_mode
            forecast = plan._forecast()
            location = plan._stock_location()
            existing = {line.product_id: line for line in plan.product_line_ids}
            creates = []
            for product, parts in sorted(forecast.items(), key=lambda item: item[0].display_name or ''):
                on_hand = (product.with_context(location=location.id).qty_available
                           if location and product.type == 'product' else 0.0)
                total = sum(parts.values())
                rounding = product.uom_id.rounding or 0.01
                suggested = float_round(max(total - max(on_hand, 0.0), 0.0), precision_rounding=rounding)
                vals = {'committed_qty': parts['committed'], 'pending_qty': parts['pending'],
                        'carried_qty': parts['carried'], 'history_qty': parts['history'],
                        'from_history': bool(parts['history']), 'suggested_qty': suggested}
                line = existing.pop(product, None)
                if line:
                    if not line.requested_edited:
                        vals['requested_qty'] = suggested
                    line.with_context(planning_sync=True).write(vals)
                else:
                    creates.append(dict(vals, plan_id=plan.id, product_id=product.id, requested_qty=suggested))
            if creates:
                Product.create(creates)
            if refresh:
                # products that left the forecast: zero, kept only when typed
                for line in existing.values():
                    if line.requested_edited:
                        line.with_context(planning_sync=True).write(dict.fromkeys(
                            ('committed_qty', 'pending_qty', 'carried_qty', 'history_qty', 'suggested_qty'), 0.0))
                    else:
                        line.with_context(planning_sync=True).unlink()

    def action_fill_forecast(self):
        self._require(USER, _('refresh plans'))
        self._require_state(('draft',), _('refreshed'))
        return self.action_refresh()

    # ── steps ──────────────────────────────────────────────────────────────
    def _require(self, group, action):
        if not self.env.su and not self.env.user.has_group(group):
            raise AccessError(_('You are not allowed to %s.', action))

    def _require_state(self, states, action):
        for plan in self:
            if plan.state not in states:
                raise UserError(_('%(plan)s cannot be %(action)s: it is %(state)s.', plan=plan.display_name,
                                  action=action, state=dict(self._fields['state'].selection)[plan.state]))

    def _require_kind(self, kind):
        for plan in self:
            if plan.plan_kind != kind:
                raise UserError(_('This step is for a %s.',
                                  dict(self._fields['plan_kind'].selection)[kind].lower()))

    def action_submit(self):
        """Location user: Confirm. The plan joins the consolidated plan of its
        program, period and start date (created when it is the first)."""
        self._require(USER, _('confirm plans'))
        self._require_kind('location')
        self._require_state(('draft',), _('confirmed'))
        for plan in self:
            if plan.to_date < fields.Date.context_today(self):
                raise UserError(_('%s has ended: it cannot be confirmed.', plan.display_name))
            if not plan.product_line_ids.filtered(lambda l: l.requested_qty > 0):
                raise UserError(_('%s requests nothing: type a Requested Qty first.', plan.display_name))
            plan.write({'state': 'submitted', 'submitted_by_id': self.env.uid})
            plan.sudo()._join_consolidated()
        return True

    def _consolidated_vals(self):
        self.ensure_one()
        source = self.program_id.source_location_id or self.warehouse_id.lot_stock_id
        return {
            'plan_kind': 'consolidated', 'program_id': self.program_id.id, 'period': self.period,
            'from_date': self.from_date, 'warehouse_id': (source.warehouse_id or self.warehouse_id).id,
            'source_location_id': source.id, 'location_dest_id': source.id, 'state': 'submitted',
        }

    def _join_consolidated(self):
        """(superuser) This confirmed location plan joins its consolidated plan."""
        self.ensure_one()
        Plan = self.with_context(planning_sync=True)
        consolidated = Plan.search([('plan_kind', '=', 'consolidated'), ('program_id', '=', self.program_id.id),
                                    ('period', '=', self.period), ('from_date', '=', self.from_date)], limit=1)
        if consolidated and consolidated.state not in OPEN_STEPS:
            raise UserError(_('%(plan)s is already approved by the HOD: a new location plan cannot join it. '
                              'Ask a Planning Manager.', plan=consolidated.display_name))
        if not consolidated:
            consolidated = Plan.create(self._consolidated_vals())
        elif consolidated.state == 'manager':
            consolidated.write({'state': 'submitted', 'first_approved_by_id': False, 'first_approved_on': False})
            consolidated.message_post(body=_('Back to the Manager: %s joined it.', self._get_html_link()))
        self.with_context(planning_sync=True).consolidated_id = consolidated
        consolidated._rebuild_lines()
        consolidated.message_post(body=_('%s joined.', self._get_html_link()))
        self.message_post(body=_('Joined %s.', consolidated._get_html_link()))

    def _rebuild_lines(self):
        """(superuser) A consolidated plan: one line per product of its
        location plans, linked to their lines."""
        Product = self.env['monthly.planning.product'].sudo().with_context(planning_sync=True)
        for plan in self.sudo():
            by_product = {line.product_id: line for line in plan.product_line_ids}
            used = set()
            for location_line in plan.location_plan_ids.product_line_ids:
                line = by_product.get(location_line.product_id)
                if not line:
                    line = by_product[location_line.product_id] = Product.create(
                        {'plan_id': plan.id, 'product_id': location_line.product_id.id})
                if location_line.consolidated_line_id != line:
                    location_line.with_context(planning_sync=True).consolidated_line_id = line
                used.add(line.id)
            plan.product_line_ids.filtered(lambda l: l.id not in used).with_context(planning_sync=True).unlink()

    def action_approve(self):
        """Manager: approves a consolidated plan; the HOD's Approved Qty
        starts at the requested total."""
        self._require(MANAGER, _('approve plans'))
        self._require_kind('consolidated')
        self._require_state(('submitted',), _('approved by the Manager'))
        for plan in self:
            for line in plan.product_line_ids:
                line.with_context(planning_sync=True).approved_qty = line.requested_qty
            plan.with_context(planning_sync=True).write({
                'state': 'manager', 'first_approved_by_id': self.env.uid,
                'first_approved_on': fields.Datetime.now()})
            for location in plan.location_plan_ids.sudo():
                location.message_post(
                    body=_('Approved by the Manager in %s: waiting for the HOD.', plan._get_html_link()))
        return True

    def action_hod_approve(self):
        """HOD: the approved quantities are final. Each location plan gets its
        share, in proportion to what it requested; everything is locked."""
        self._require(HOD, _('give the HOD approval'))
        self._require_kind('consolidated')
        self._require_state(('manager',), _('approved by the HOD'))
        now = fields.Datetime.now()
        for plan in self:
            plan.sudo().product_line_ids._share_out()
            vals = {'state': 'approved', 'approved_by_id': self.env.uid, 'approved_on': now}
            plan.with_context(planning_sync=True).write(vals)
            for location in plan.location_plan_ids.sudo():
                location.with_context(planning_sync=True).write(vals)
                location._freeze_program_lines()
                location.message_post(body=_('Approved by the HOD in %s: the approved quantities are set and '
                                             'locked. Transfers can start.', plan._get_html_link()))
        return True

    def _freeze_program_lines(self):
        """The figures of every counted program line are frozen (variance)."""
        self.ensure_one()
        Line = self.env['planning.line'].sudo().with_context(planning_sync=True)
        for line in Line.browse(self.line_ids.ids):
            counted = line.status in COUNTED
            line.write({'frozen': counted, 'planned_qty': line.quantity if counted else 0.0,
                        'planned_amount': line.amount if counted else 0.0})

    def action_withdraw(self):
        """Location user: takes a confirmed plan back to Draft while the HOD
        has not decided (it leaves the consolidated plan)."""
        self._require(USER, _('withdraw plans'))
        self._require_kind('location')
        self._require_state(OPEN_STEPS, _('withdrawn'))
        self._send_back(_('Withdrawn by %s.', self.env.user.name))
        return True

    def _send_back(self, reason):
        """(location plans) Back to Draft, out of their consolidated plan,
        which follows (and goes away when empty)."""
        consolidated = self.sudo().consolidated_id
        for plan in self:
            if plan.sudo().consolidated_id.state not in OPEN_STEPS + (False,):
                raise UserError(_('%s is approved by the HOD: it cannot leave its consolidated plan.',
                                  plan.display_name))
            plan.sudo().product_line_ids.with_context(planning_sync=True).write(
                {'consolidated_line_id': False, 'approved_qty': 0.0})
            plan.with_context(planning_sync=True).write({'state': 'draft', 'consolidated_id': False,
                                                          'submitted_by_id': False})
            plan.message_post(body=_('Back to Draft. Reason: %s', reason))
        for cons in consolidated:
            cons.message_post(body=_('Left the plan: %(plans)s. Reason: %(reason)s',
                                     plans=', '.join(self.mapped('display_name')),
                                     reason=reason))
            if not cons.location_plan_ids:
                cons.with_context(planning_sync=True).unlink()
                continue
            cons._rebuild_lines()
            if cons.state == 'manager':
                cons.with_context(planning_sync=True).write(
                    {'state': 'submitted', 'first_approved_by_id': False, 'first_approved_on': False})

    def action_reset_draft_wizard(self):
        self._require(MANAGER, _('send plans back'))
        self._require_state(('submitted', 'manager', 'approved'), _('sent back'))
        return {
            'type': 'ir.actions.act_window', 'name': _('Send Back'), 'res_model': 'planning.reset.wizard',
            'view_mode': 'form', 'target': 'new', 'context': {'default_plan_ids': [(6, 0, self.ids)]},
        }

    def _reset_draft(self, reason, location_plans=None):
        """Manager, with a reason:
        - a location plan not decided by the HOD: back to Draft;
        - a consolidated plan before the HOD: its location plans (all, or
          those chosen) back to Draft;
        - a consolidated plan approved by the HOD, nothing transferred yet:
          back to the HOD (its location plans back to Confirmed)."""
        self._require(MANAGER, _('send plans back'))
        self._require_state(('submitted', 'manager', 'approved'), _('sent back'))
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_('Please give the reason.'))
        for plan in self:
            if plan.plan_kind == 'location':
                if plan.state == 'approved':
                    raise UserError(_('%s is approved by the HOD: send its consolidated plan back instead.',
                                      plan.display_name))
                plan._send_back(reason)
            elif plan.state in OPEN_STEPS:
                chosen = (location_plans & plan.location_plan_ids) if location_plans else plan.location_plan_ids
                chosen._send_back(reason)
            else:
                plan._back_to_hod(reason)
        return True

    def _back_to_hod(self, reason):
        self.ensure_one()
        locations = self.location_plan_ids.sudo()
        if locations.product_line_ids.move_ids.filtered(lambda m: m.state != 'cancel'):
            raise UserError(_('%s has transfers already: it cannot go back to the HOD.', self.display_name))
        locations.product_line_ids.with_context(planning_sync=True).write({'approved_qty': 0.0, 'transfer_qty': 0.0})
        Line = self.env['planning.line'].sudo().with_context(planning_sync=True)
        Line.browse(locations.line_ids.ids).write({'frozen': False, 'planned_qty': 0.0, 'planned_amount': 0.0})
        reset = {'approved_by_id': False, 'approved_on': False}
        locations.with_context(planning_sync=True).write(dict(reset, state='submitted'))
        self.with_context(planning_sync=True).write(dict(reset, state='manager'))
        for plan in self | locations:
            plan.message_post(body=_('Back to the HOD. Reason: %s', reason))

    def action_transfer(self):
        """Location plan approved: the lines with a Transfer Qty go to its
        location (one internal transfer)."""
        self._require(USER, _('transfer'))
        self._require_kind('location')
        self._require_state(('approved',), _('transferred'))
        pickings = self.product_line_ids._transfer()
        if not pickings:
            raise UserError(_('Type a Transfer Qty on the lines to send.'))
        return {'type': 'ir.actions.act_window', 'name': _('Transfer'), 'res_model': 'stock.picking',
                'view_mode': 'form', 'res_id': pickings[:1].id, 'target': 'current'} if len(pickings) == 1 else True

    def _check_done(self):
        """Approved ↔ Done: a location plan is done when every approved
        quantity is transferred; a consolidated plan when all its location
        plans are."""
        Plan = self.sudo().with_context(planning_sync=True)
        for plan in Plan.browse(self.ids).filtered(lambda p: p.plan_kind == 'location'
                                                   and p.state in ('approved', 'done')):
            lines = plan.product_line_ids.filtered(lambda l: l.approved_qty > 0)
            complete = bool(lines) and all(float_is_zero(l.remaining_qty, precision_rounding=l.uom_id.rounding
                                                         or 0.01) for l in lines)
            target = 'done' if complete else 'approved'
            if plan.state != target:
                plan.state = target
        for cons in Plan.browse(self.ids).consolidated_id | Plan.browse(self.ids).filtered(
                lambda p: p.plan_kind == 'consolidated'):
            if cons.state not in ('approved', 'done'):
                continue
            target = 'done' if all(p.state == 'done' for p in cons.location_plan_ids) else 'approved'
            if cons.state != target:
                cons.state = target

    # ── copy to next period ────────────────────────────────────────────────
    def action_copy_next(self):
        """The next location plan (start = end + 1 day), same Branch / Site,
        warehouse, location and program; its forecast is filled."""
        self.ensure_one()
        self._require(USER, _('create plans'))
        self._require_kind('location')
        start = self.to_date + timedelta(days=1)
        next_plan = self.create({
            'period': self.period, 'from_date': start,
            'program_id': self.program_id.id, 'location_dest_id': self.location_dest_id.id,
        })
        next_plan.message_post(body=_('Copied from %s.', self._get_html_link()))
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': next_plan.id,
                'view_mode': 'form', 'target': 'current'}

    # ── buttons opening lists / wizards ────────────────────────────────────
    def action_open_import_wizard(self):
        self.ensure_one()
        self._require_kind('location')
        self._require_state(('draft',), _('changed'))
        return {
            'type': 'ir.actions.act_window', 'name': _('Import Requested Quantities from Excel'),
            'res_model': 'import.monthly.planning.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_monthly_planning_id': self.id},
        }

    def action_shortfall(self):
        """Consolidated plan: what the source location does not cover →
        Purchase Requisition (or a transfer from another warehouse)."""
        self.ensure_one()
        self._require_kind('consolidated')
        lines = self.product_line_ids.filtered(lambda l: (l.approved_qty or l.requested_qty) > 0)
        if not lines:
            raise UserError(_('Nothing is requested in %s.', self.display_name))
        mode = 'difference' if lines.filtered(lambda l: l.purchase_requisition_ids or l.supply_picking_ids) \
            else 'full'
        return {
            'type': 'ir.actions.act_window',
            'name': _('Generate Difference Purchase Requisition') if mode == 'difference'
            else _('Generate Purchase Requisition'),
            'res_model': 'monthly.planning.pr.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'planning_product_ids': lines.ids, 'default_mode': mode,
                        'default_origin': self.display_name},
        }

    def action_open_lines(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Program lines of %s', self.display_name),
            'res_model': 'planning.line', 'view_mode': 'tree,pivot,graph,form',
            'domain': [('plan_id', '=', self.id)],
            'context': dict({'create': False},
                            **({'search_default_%s' % self.env.context['planning_filter']: 1}
                               if self.env.context.get('planning_filter') else {})),
        }

    def action_open_location_plans(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Location Plans'), 'res_model': self._name,
                'view_mode': 'tree,form', 'domain': [('consolidated_id', '=', self.id)],
                'context': {'create': False}}

    def action_open_pickings(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Transfers'), 'res_model': 'stock.picking',
                'view_mode': 'tree,form', 'domain': [('id', 'in', self._pickings().ids)],
                'context': {'create': False}}

    # ── daily jobs ─────────────────────────────────────────────────────────
    @api.model
    def _cron_close_plans(self):
        """A plan closes itself the day after its end date, unless it still
        has goods to transfer (approved) or waits for a decision."""
        today = fields.Date.context_today(self)
        plans = self.sudo().search([('state', 'in', ('draft', 'done')), ('to_date', '<', today)])
        plans.with_context(planning_sync=True).write({'state': 'closed', 'closed_on': today})
        if plans:
            _logger.info('Planning: %d plan(s) closed.', len(plans))
        return plans

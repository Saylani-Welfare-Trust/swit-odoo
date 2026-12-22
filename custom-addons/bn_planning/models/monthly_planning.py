import logging
from collections import defaultdict
from datetime import datetime, time, timedelta

from dateutil.relativedelta import relativedelta

from odoo import Command, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare, float_is_zero, float_round

_logger = logging.getLogger(__name__)

MANAGER = 'bn_planning.group_planning_manager'
HOD = 'bn_planning.group_planning_hod'
USER = 'bn_planning.group_planning_user'
PERIODS = [('daily', 'Daily'), ('weekly', 'Weekly'), ('monthly', 'Monthly'), ('custom', 'Custom')]
# a schedule repeats a fixed period
SCHEDULE_PERIODS = PERIODS[:3]
# what may still change on a plan past Draft (steps, links)
LOCKED_WRITABLE = {'state', 'first_approved_by_id', 'first_approved_on', 'approved_by_id', 'approved_on',
                   'submitted_by_id', 'consolidated_id', 'closed_on', 'message_main_attachment_id',
                   'activity_ids', 'name'}
# a Consolidate merges these: not the Manager's or HOD's decision yet
CONSOLIDATE_STATES = ('submitted',)
# the steps before the HOD decides: a location plan can still leave the consolidated plan
OPEN_STEPS = ('submitted', 'manager')
# what the form sends back of the lines it previewed: the server reads the trend itself
TREND_KEYS = ('used_qty', 'suggested_qty', 'from_trend')
from .planning_program import USED_USAGES


def period_end(period, start):
    """Last day of a plan of ``period`` starting on ``start``: daily = the same
    day, weekly = start + 6 days, monthly = the same day next month − 1 day (a
    shorter next month clips that day to its last day first: 31 Jan → 27 Feb).
    Custom: typed by the user (False here)."""
    if not start or period == 'custom':
        return False
    if period == 'daily':
        return start
    if period == 'weekly':
        return start + timedelta(days=6)
    return start + relativedelta(months=1) - timedelta(days=1)


def period_step(period, days=None):
    """The length of a period; a custom one: ``days`` long."""
    if period == 'custom':
        return relativedelta(days=max(days or 1, 1))
    return {'daily': relativedelta(days=1), 'weekly': relativedelta(weeks=1)}.get(period, relativedelta(months=1))


def round_up(quantity, uom):
    """``quantity`` rounded up to what can be requested: whole pieces for
    counted goods (Units, Dozens...), the unit's rounding for weights and
    volumes."""
    rounding = uom.rounding or 0.01
    units = uom.env.ref('uom.product_uom_categ_unit', raise_if_not_found=False)
    if units and uom.category_id == units:
        rounding = max(rounding, 1.0)
    return float_round(quantity, precision_rounding=rounding, rounding_method='UP')


class MonthlyPlanning(models.Model):
    """A plan of goods.

    Location Plan: one location, one program, one period (a day, a week, a
    month or a custom date range), every product. Its lines are filled from what the program used at
    the location in its last periods of the same length (Avg. Used); Requested
    = Avg. Used (+/- the adjustment of the Planning Setup) − On Hand, which the
    location may change before confirming. Consolidated Plan: one per
    confirmed location plan; the Manager may merge those of the same program
    (Consolidate) and approves them. The HOD
    sets the approved quantity per product, shared back to the location plans
    in proportion; then the quantities are locked and the locations transfer
    up to their approved quantity."""
    _name = 'monthly.planning'
    _description = 'Plan'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'from_date desc, id desc'

    name = fields.Char(string='Name', tracking=True, copy=False,
                       help='Proposed from the period, start date, program and location when left empty.')
    legacy = fields.Boolean('Old Plan', readonly=True, copy=False,
                            help='A plan made before location and consolidated plans: kept to read.')
    plan_kind = fields.Selection([('location', 'Location Plan'), ('consolidated', 'Consolidated Plan')],
                                 string='Plan Kind', required=True, default='location', readonly=True, index=True,
                                 tracking=True)
    program_id = fields.Many2one('planning.program', string='Program', tracking=True, index=True,
                                 ondelete='restrict',
                                 help='What the plan is for. Its Avg. Used is read from the stock moves of this '
                                      "program's operation types (Planning › Configuration › Programs).")
    program_how = fields.Text(related='program_id.how_it_works', string='How Avg. Used Is Read')
    period = fields.Selection(PERIODS, string='Period', required=True, default='monthly', tracking=True)
    from_date = fields.Date(string='Start Date', required=True, tracking=True,
                            default=lambda self: fields.Date.context_today(self) + timedelta(days=1))
    to_date = fields.Date(string='End Date', compute='_compute_to_date', store=True, readonly=False,
                          precompute=True, tracking=True,
                          help='Computed from the period and start date; typed for a Custom period.')
    warehouse_id = fields.Many2one('stock.warehouse', string='Warehouse', tracking=True,
                                   compute='_compute_warehouse_id', store=True, readonly=True,
                                   help="Location Plan: the warehouse of its Location.")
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
    consolidated_id = fields.Many2one('monthly.planning', string='Consolidated Plan', readonly=True, copy=False,
                                      index='btree_not_null', ondelete='set null',
                                      domain=[('plan_kind', '=', 'consolidated')])
    location_plan_ids = fields.One2many('monthly.planning', 'consolidated_id', string='Location Plans',
                                        readonly=True)
    location_plan_count = fields.Integer(compute='_compute_location_plans')
    picking_count = fields.Integer('Transfers', compute='_compute_picking_count')

    location_dest_id = fields.Many2one('stock.location', string='Location',
                                       domain="[('usage', '=', 'internal')]",
                                       help="Location Plan: the location it plans for. What it used is read "
                                            "there, its goods go there; the plan's Branch / Site and warehouse "
                                            "are this location's.")
    trend_from = fields.Date('Trend From', readonly=True, copy=False,
                             help='The first day of the periods the Avg. Used was read from.')
    trend_periods = fields.Integer('Trend Periods', readonly=True, copy=False,
                                   help='How many earlier periods the Avg. Used is the average of (fewer when '
                                        'the location is newer).')
    trend_note = fields.Char('Trend', compute='_compute_trend_note')
    fill_note = fields.Text('Why Nothing Is Suggested', compute='_compute_fill_note',
                            help='Draft location plan asking for nothing: why (stock covers it, no use found, '
                                 'operation types missing from the program).')

    created_by = fields.Many2one('res.users', string='Created By', default=lambda self: self.env.user,
                                 readonly=True, copy=False)
    submitted_by_id = fields.Many2one('res.users', string='Confirmed By', readonly=True, copy=False)
    first_approved_by_id = fields.Many2one('res.users', string='Manager Approval', readonly=True, copy=False)
    first_approved_on = fields.Datetime('Manager Approved On', readonly=True, copy=False)
    approved_by_id = fields.Many2one('res.users', string='HOD Approval', readonly=True, copy=False)
    approved_on = fields.Datetime(string='HOD Approved On', readonly=True, copy=False)
    closed_on = fields.Date(readonly=True, copy=False)

    # ── computes ───────────────────────────────────────────────────────────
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
            if plan.period == 'custom':
                # typed: kept (a new custom plan starts as one day)
                plan.to_date = plan.to_date or plan.from_date
            else:
                plan.to_date = period_end(plan.period, plan.from_date)

    def _days(self):
        self.ensure_one()
        return (self.to_date - self.from_date).days + 1 if self.from_date and self.to_date else 1

    @api.depends('trend_from', 'trend_periods', 'period', 'from_date', 'plan_kind', 'legacy')
    def _compute_trend_note(self):
        labels = {'daily': _('days'), 'weekly': _('weeks'), 'monthly': _('months')}
        for plan in self:
            if plan.period == 'custom':
                labels['custom'] = _('periods of %s days', plan._days())
            if plan.plan_kind != 'location' or plan.legacy or not plan.from_date:
                plan.trend_note = False
            elif not plan.trend_periods:
                plan.trend_note = _('No earlier use of this program at this location: add the products and type '
                                    'the quantities.')
            else:
                plan.trend_note = _('Average of the last %(n)s %(unit)s (%(start)s → %(end)s)',
                                    n=plan.trend_periods, unit=labels.get(plan.period, ''),
                                    start=plan.trend_from,
                                    end=min(plan.from_date, fields.Date.context_today(plan) + timedelta(days=1))
                                    - timedelta(days=1))

    @api.depends('program_id', 'location_dest_id', 'period', 'from_date', 'state', 'plan_kind', 'legacy',
                 'product_line_ids.requested_qty', 'product_line_ids.used_qty', 'product_line_ids.suggested_qty')
    def _compute_fill_note(self):
        for plan in self:
            if plan.plan_kind != 'location' or plan.state != 'draft' or plan.legacy \
                    or any(line.requested_qty > 0 for line in plan.product_line_ids):
                plan.fill_note = False
            else:
                plan.fill_note = plan._diagnose() or False

    def _diagnose(self):
        """Why this Draft location plan asks for nothing, in words."""
        self.ensure_one()
        if not self.location_dest_id:
            return _('Choose the Location: Avg. Used is read there.')
        if not self.program_id:
            return _('Choose the Program: Avg. Used is read from its operation types.')
        if not self.from_date:
            return False
        notes = []
        covered = self.product_line_ids.filtered(lambda l: l.used_qty > 0 and l.suggested_qty <= 0)
        if covered:
            notes.append(_('Covered by stock: %(products)s. Their On Hand is at least what %(n)s period(s) need '
                           '(Avg. Used × Cover, Planning Setup), so Suggested is 0. Type a Requested Qty to ask anyway.',
                           products=', '.join(covered.mapped('product_id.display_name')[:10])
                           + (' …' if len(covered) > 10 else ''),
                           n=self.env['planning.setup']._for_company().cover_periods or 1))
        if self.product_line_ids.filtered(lambda l: l.used_qty > 0):
            return '\n'.join(notes)
        windows = self._trend_windows()
        location = self.location_dest_id.display_name
        program = self.program_id
        if not windows:
            notes.append(_('Nothing was ever moved in or out of %s: there is no use to average. Add the products '
                           'and type the quantities.', location))
            return '\n'.join(notes)
        start, end = windows[-1][0], windows[0][1]
        Move = self.env['stock.move'].sudo()
        inside = self.env['stock.location'].sudo().with_context(active_test=False).search(
            [('id', 'child_of', self.location_dest_id.id)]).ids
        out = [('state', '=', 'done'), ('date', '>=', datetime.combine(start, time.min)),
               ('date', '<', datetime.combine(end + timedelta(days=1), time.min)),
               ('location_id', 'in', inside), ('location_dest_id', 'not in', inside),
               ('location_dest_id.usage', '!=', 'inventory')]
        groups = Move._read_group(out, ['picking_type_id'], ['__count'])
        total = sum(count for _type, count in groups)
        if not total:
            notes.append(_('Nothing left %(location)s from %(start)s to %(end)s: there is no use to average. Add '
                           'the products and type the quantities.', location=location, start=start, end=end))
            return '\n'.join(notes)
        counted = program._move_domain() if program.operation_type_ids else \
            [('location_dest_id.usage', 'in', USED_USAGES)] + program._move_domain()
        matching = {picking_type for picking_type, _count in Move._read_group(
            out + counted, ['picking_type_id'], ['__count'])}
        others = ', '.join('%s (%s)' % (picking_type.display_name if picking_type else _('no operation type'), count)
                           for picking_type, count in sorted(groups, key=lambda g: -g[1])
                           if picking_type not in matching)
        if not program.operation_type_ids:
            notes.append(_('%(program)s has no Operation Types: only what %(location)s gave to customers or '
                           'production counts. From %(start)s to %(end)s goods left it through: %(others)s. If they '
                           'were for %(program)s, add those operation types to it (Planning › Configuration › '
                           'Programs), then Refresh.', program=program.name, location=location, start=start,
                           end=end, others=others or '-'))
        elif others:
            notes.append(_('From %(start)s to %(end)s, %(total)s stock move(s) left %(location)s, none through the '
                           'operation types of %(program)s (%(types)s). They went through: %(others)s. If those were '
                           'for %(program)s, add the operation types to it (Planning › Configuration › Programs), '
                           'then Refresh.', start=start, end=end, total=total, location=location,
                           program=program.name, types=', '.join(program.operation_type_ids.mapped('display_name')),
                           others=others))
        else:
            notes.append(_('What %(program)s used at %(location)s came back (returns) or is outside its product '
                           'categories: nothing is left to average.', program=program.name, location=location))
        return '\n'.join(notes)

    @api.depends('location_plan_ids')
    def _compute_location_plans(self):
        for plan in self:
            plan.location_plan_count = len(plan.location_plan_ids)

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
        program = self.program_id.name or ''
        if self.plan_kind == 'consolidated':
            locations = self.sudo().location_plan_ids.location_dest_id
            where = locations.display_name if len(locations) == 1 else \
                (_('%s locations', len(locations)) if locations else '')
            parts = (_('Consolidated'), label.lower(), _('plan'), start, '·' if program else '', program,
                     '·' if where else '', where)
        else:
            where = self.location_dest_id.display_name or self.warehouse_id.name or ''
            parts = (label, _('plan'), start, '·' if program else '', program, '·' if where else '', where)
        return ' '.join(part for part in parts if part)

    def _stock_location(self):
        """Where the stock of a location plan is read: its location. A
        consolidated plan has none: its goods leave from the warehouses
        holding them."""
        self.ensure_one()
        if self.plan_kind == 'consolidated':
            return self.env['stock.location']
        return self.location_dest_id or self.warehouse_id.lot_stock_id

    def _supply_warehouses(self):
        """The warehouses the plan's goods can leave from: of a consolidated
        plan, all but those its location plans receive in; of a location
        plan, all (its own location is left out by _supply_route)."""
        self.ensure_one()
        Warehouse = self.env['stock.warehouse'].sudo()
        receivers = self.sudo().location_plan_ids.warehouse_id if self.plan_kind == 'consolidated' else Warehouse
        return Warehouse.search([('company_id', '=', self.env.company.id), ('id', 'not in', receivers.ids)])

    def _supply_route(self, needs):
        """(operation type, source) of a location plan's transfer: the Monthly
        Planning type of the warehouse holding the goods, from its default
        source (never the plan's own location or a place inside it). The one
        covering everything (free stock), else the one covering the most; the
        storekeeper may change the Source Location on the transfer."""
        self.ensure_one()
        dest = self.sudo().location_dest_id
        best, best_score = None, -1.0
        for warehouse in self._supply_warehouses():
            # superuser: a location user may not read the stores it is supplied from
            picking_type = warehouse._program_type('planning').sudo()
            source = picking_type.default_location_src_id or warehouse.lot_stock_id
            if not source or source == dest or source._child_of(dest):
                continue
            score = 0.0
            for product, qty in needs:
                free = product.with_context(location=source.id).free_qty
                if dest._child_of(source):
                    # the plan's own location is inside this source: its stock is not a supply
                    free -= product.with_context(location=dest.id).free_qty
                score += min(max(free, 0.0), qty) / qty if qty else 1.0
            if score >= len(needs) - 1e-9:
                return picking_type, source
            if score > best_score:
                best, best_score = (picking_type, source), score
        if not best:
            raise UserError(_('No warehouse can send the goods of %s: create a warehouse (or stock location) '
                              'other than its location.', self.display_name))
        return best

    # ── checks ─────────────────────────────────────────────────────────────
    @api.constrains('node_id', 'location_dest_id', 'plan_kind', 'program_id')
    def _check_node(self):
        if self.env.context.get('planning_migration'):
            return
        for plan in self.filtered(lambda p: p.plan_kind == 'location' and not p.legacy):
            if not plan.location_dest_id:
                raise ValidationError(_('Choose the Location of the plan.'))
            if not plan.program_id:
                raise ValidationError(_('Choose the Program of the plan.'))
            if not plan.node_id:
                raise ValidationError(_(
                    'The location %s has no Branch / Site: set the Branch / Site of its warehouse (or tag the '
                    'location) first.', plan.location_dest_id.display_name))

    @api.constrains('period', 'from_date', 'location_dest_id', 'plan_kind', 'program_id')
    def _check_overlap(self):
        """A location has one plan per program for any day (a week inside a
        month would ask twice for the same goods)."""
        if self.env.context.get('planning_migration'):
            return
        for plan in self.filtered(lambda p: p.plan_kind == 'location' and not p.legacy):
            others = self.sudo().search([
                ('id', '!=', plan.id), ('plan_kind', '=', 'location'), ('legacy', '=', False),
                ('location_dest_id', '=', plan.location_dest_id.id), ('program_id', '=', plan.program_id.id),
                ('from_date', '<=', plan.to_date), ('to_date', '>=', plan.from_date)])
            if others:
                raise ValidationError(_(
                    '%(location)s already has a %(program)s plan on these days: %(plans)s. A location has one plan '
                    'per program for any day.', location=plan.location_dest_id.display_name,
                    program=plan.program_id.name,
                    plans=', '.join('%s (%s → %s)' % (o.display_name, o.from_date, o.to_date) for o in others)))

    @api.constrains('from_date', 'to_date')
    def _check_dates(self):
        for plan in self:
            if plan.from_date and plan.to_date and plan.to_date < plan.from_date:
                raise ValidationError(_('The End Date of %s is before its Start Date.', plan.display_name))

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
            if warehouse and vals.get('plan_kind') != 'consolidated':
                # a location plan given only a warehouse (imports, old callers): its stock location
                vals.setdefault('location_dest_id', warehouse.lot_stock_id.id)
            if 'product_line_ids' in vals and not self._sync_context():
                vals['product_line_ids'] = self._strip_trend(vals['product_line_ids'])[0]
        plans = super().create(vals_list)
        for plan in plans.filtered(lambda p: not p.name):
            plan.name = plan._default_name()
        if not self.env.context.get('planning_migration') and not self.env.context.get('planning_no_fill'):
            plans.filtered(lambda p: p.plan_kind == 'location' and not p.legacy)._fill_lines()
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
                    if keys - allowed:
                        raise UserError(_('%s follows its location plans: change them there.', plan.display_name))
                elif plan.state != 'draft' and keys - allowed:
                    raise UserError(_('The plan %s is confirmed: it is changed in Draft only (a Planning Manager '
                                      'sends it back).', plan.display_name))
        moved = set(vals) & {'period', 'from_date', 'to_date', 'location_dest_id', 'program_id'}
        if 'product_line_ids' in vals and not self._sync_context():
            commands, previewed = self._strip_trend(vals['product_line_ids'])
            vals = dict(vals, product_line_ids=commands)
            moved = moved or previewed
        res = super().write(vals)
        if moved and not self.env.context.get('planning_migration'):
            self.filtered(lambda p: p.plan_kind == 'location' and p.state == 'draft'
                          and not p.legacy)._fill_lines(refresh=True)
        return res

    def _sync_context(self):
        return self.env.context.get('planning_sync') or self.env.context.get('planning_migration')

    @api.model
    def _strip_trend(self, commands):
        """(commands, previewed): the line commands of a form, without what
        the form only previewed: Avg. Used and Suggested (the server reads the
        trend again when it saves), and the previewed lines left as they were
        (made again by the fill). A previewed line whose Requested Qty was
        typed is kept with it."""
        if not isinstance(commands, (list, tuple)):
            return commands, False
        result, previewed = [], False
        for command in commands:
            if isinstance(command, (list, tuple)) and len(command) == 3 and isinstance(command[2], dict) \
                    and command[0] in (Command.CREATE, Command.UPDATE):
                vals = dict(command[2])
                if command[0] == Command.CREATE and vals.get('from_trend'):
                    previewed = True
                    if float_compare(vals.get('requested_qty') or 0.0, vals.get('suggested_qty') or 0.0,
                                     precision_digits=6) == 0:
                        continue
                for key in TREND_KEYS:
                    vals.pop(key, None)
                if command[0] == Command.UPDATE and not vals:
                    continue
                command = (command[0], command[1], vals)
            result.append(command)
        return result, previewed

    @api.onchange('program_id', 'location_dest_id', 'period', 'from_date', 'to_date')
    def _onchange_preview_lines(self):
        """The lines appear as soon as the program, location, period or start
        date is chosen: the trend is read now (saved, it is read again). Lines
        added or typed by hand stay."""
        if self.plan_kind != 'location' or self.state != 'draft' or self.legacy \
                or not (self.location_dest_id and self.program_id and self.from_date and self.period):
            return
        rows, windows = self._trend_rows()
        self.trend_from = windows[-1][0] if windows else False
        self.trend_periods = len(windows)
        drop = self.product_line_ids.filtered(lambda l: l.from_trend and not l.requested_edited and float_compare(
            l.requested_qty, l.suggested_qty, precision_digits=6) == 0)
        lines = self.product_line_ids - drop
        kept = {line.product_id: line for line in lines}
        for line in lines:
            if line.product_id not in {row[0] for row in rows}:
                line.update({'used_qty': 0.0, 'suggested_qty': 0.0, 'from_trend': False})
        Line = self.env['monthly.planning.product']
        for product, used, suggested in rows:
            line = kept.get(product)
            if line:
                line.update({'used_qty': used, 'suggested_qty': suggested})
            else:
                lines |= Line.new({'product_id': product.id, 'used_qty': used, 'suggested_qty': suggested,
                                   'requested_qty': suggested, 'from_trend': True})
        self.product_line_ids = lines

    def unlink(self):
        if not self.env.context.get('planning_sync'):
            for plan in self:
                if plan.plan_kind == 'consolidated':
                    raise UserError(_('A consolidated plan goes away when its location plans are sent back '
                                      '(or when it is consolidated into another).'))
                if plan.state != 'draft':
                    raise UserError(_('Only a Draft plan can be deleted: %s is not.', plan.display_name))
        return super().unlink()

    def copy(self, default=None):
        raise UserError(_('Use "Copy to Next Period" to start the next plan.'))

    # ── trend ──────────────────────────────────────────────────────────────
    def _trend_windows(self):
        """[(first day, last day)] of the earlier periods of the same length
        the Avg. Used is read from, the latest first (Planning Setup: how many).
        Periods before the location's first stock move are left out: a new
        location is not averaged with periods it did not exist in."""
        self.ensure_one()
        count = max(self.env['planning.setup']._for_company().trend_periods or 3, 1)
        step = period_step(self.period, self._days())
        # a plan starting later is read from the periods up to today: the days
        # between today and its start have no use yet
        anchor = min(self.from_date, fields.Date.context_today(self) + timedelta(days=1))
        windows = []
        for n in range(1, count + 1):
            start = anchor - step * n
            end = anchor - step * (n - 1) - timedelta(days=1)
            windows.append((start, end))
        first = self.env['stock.move'].sudo().search([
            ('state', '=', 'done'), '|', ('location_id', 'child_of', self.location_dest_id.id),
            ('location_dest_id', 'child_of', self.location_dest_id.id)], order='date asc', limit=1)
        # (the location's first move, not the program's: a program not used for
        # a while is averaged with its empty periods)
        if not first:
            return []
        first_day = fields.Date.context_today(self, first.date)
        return [(start, end) for start, end in windows if end >= first_day]

    def _used(self, date_from, date_to):
        """{product: quantity} the plan's program used at its location from
        ``date_from`` to ``date_to``, in each product's own unit, less what
        came back (returns).

        A program with operation types: what left the location through them,
        wherever it went (beneficiaries, a transit or ME location, production,
        a department). A program without: what the location gave to customers
        or production. Its Product Categories, if any, limit the products.
        Transfers between the stock locations of the location itself, stock
        counts and scrap are never use."""
        self.ensure_one()
        Move = self.env['stock.move'].sudo()
        start = datetime.combine(date_from, time.min)
        end = datetime.combine(date_to + timedelta(days=1), time.min)
        location = self.location_dest_id
        program = self.program_id
        base = [('state', '=', 'done'), ('date', '>=', start), ('date', '<', end),
                ('product_id.type', 'in', ('product', 'consu'))]
        program_moves = program._move_domain() if program else []
        if program and program.operation_type_ids:
            inside = self.env['stock.location'].sudo().with_context(active_test=False).search(
                [('id', 'child_of', location.id)]).ids
            out = [('location_id', 'in', inside), ('location_dest_id', 'not in', inside),
                   ('location_dest_id.usage', '!=', 'inventory')] + program_moves
            back = [('location_dest_id', 'in', inside), ('location_id', 'not in', inside),
                    ('origin_returned_move_id', '!=', False)] + program._move_domain('origin_returned_move_id.')
        else:
            out = [('location_id', 'child_of', location.id), ('location_dest_id.usage', 'in', USED_USAGES)] \
                + program_moves
            back = [('location_dest_id', 'child_of', location.id), ('location_id.usage', 'in', USED_USAGES),
                    ('origin_returned_move_id', '!=', False)] + program_moves
        used = defaultdict(float)
        for product, quantity in Move._read_group(base + out, ['product_id'], ['product_qty:sum']):
            used[product] += quantity
        for product, quantity in Move._read_group(base + back, ['product_id'], ['product_qty:sum']):
            used[product] -= quantity
        return {product: qty for product, qty in used.items() if qty > 0}

    def _trend(self):
        """({product: average used per period}, windows)."""
        self.ensure_one()
        windows = self._trend_windows()
        totals = defaultdict(float)
        for start, end in windows:
            for product, quantity in self._used(start, end).items():
                totals[product] += quantity
        average = {product: total / len(windows) for product, total in totals.items()} if windows else {}
        return average, windows

    def _on_hand(self, products):
        """{product: quantity} on hand at this plan's stock location (and
        below it), read from the stock now."""
        self.ensure_one()
        location = self._stock_location()
        if not location or not products:
            return {}
        groups = self.env['stock.quant'].sudo()._read_group(
            [('location_id', 'child_of', location.id), ('product_id', 'in', [p.id for p in products])],
            ['product_id'], ['quantity:sum'])
        return {product: quantity for product, quantity in groups}

    def _trend_rows(self):
        """([(product, Avg. Used, Suggested)], windows) of this location
        plan, by product name. Suggested = Avg. Used × (1 + Adjustment %) ×
        Cover − On Hand, never below 0, rounded up."""
        self.ensure_one()
        setup = self.env['planning.setup']._for_company()
        adjust = 1.0 + (setup.trend_adjust or 0.0) / 100.0
        cover = max(setup.cover_periods or 1, 1)
        average, windows = self._trend()
        on_hand_of = self._on_hand(list(average))
        rows = []
        for product in sorted(average, key=lambda p: p.display_name or ''):
            uom = product.uom_id
            used = float_round(average[product], precision_rounding=uom.rounding or 0.01)
            on_hand = max(on_hand_of.get(product, 0.0), 0.0)
            rows.append((product, used, round_up(max(average[product] * adjust * cover - on_hand, 0.0), uom)))
        return rows, windows

    def _fill_lines(self, refresh=False):
        """Fill the lines of Draft location plans from the trend: a line per
        product the location used, Avg. Used and Suggested updated;
        Requested Qty follows Suggested unless the user typed it. On refresh,
        the lines no longer used and never typed go away."""
        Product = self.env['monthly.planning.product'].with_context(planning_sync=True)
        for plan in self:
            if plan.plan_kind != 'location' or plan.state != 'draft' or plan.legacy or not plan.location_dest_id:
                continue
            rows, windows = plan._trend_rows()
            plan.with_context(planning_sync=True).write({
                'trend_from': windows[-1][0] if windows else False, 'trend_periods': len(windows)})
            existing = {line.product_id: line for line in plan.product_line_ids}
            creates = []
            for product, used, suggested in rows:
                vals = {'used_qty': used, 'suggested_qty': suggested, 'from_trend': True}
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
                for line in existing.values():
                    if line.requested_edited or not line.from_trend:
                        line.with_context(planning_sync=True).write(
                            {'used_qty': 0.0, 'suggested_qty': 0.0, 'from_trend': False})
                    else:
                        line.with_context(planning_sync=True).unlink()

    def action_refresh(self):
        """Draft location plan: read the trend again (the quantities typed by
        hand are kept)."""
        self._require(USER, _('refresh plans'))
        self._require_kind('location')
        self._require_state(('draft',), _('refreshed'))
        self._fill_lines(refresh=True)
        return True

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
        """Location user: Confirm. Avg. Used is read again, then the plan goes
        to the Planning Manager as a consolidated plan of its own (the Manager
        may merge those of the same program: Consolidate)."""
        self._require(USER, _('confirm plans'))
        self._require_kind('location')
        self._require_state(('draft',), _('confirmed'))
        for plan in self:
            if plan.to_date < fields.Date.context_today(self):
                raise UserError(_('%s has ended: it cannot be confirmed.', plan.display_name))
            # Location, Program and Branch / Site are checked only when edited: plans made
            # before programs existed have none and would make a consolidated plan without one
            plan._check_node()
            # what was used since the plan was made counts too (typed quantities are kept)
            plan._fill_lines(refresh=True)
            if not plan.product_line_ids.filtered(lambda l: l.requested_qty > 0):
                raise UserError(_('%(plan)s requests nothing: type a Requested Qty for what you need.\n\n%(why)s',
                                  plan=plan.display_name, why=plan._diagnose() or ''))
            plan.write({'state': 'submitted', 'submitted_by_id': self.env.uid})
            plan.sudo()._join_consolidated()
        return True

    def _consolidated_vals(self):
        self.ensure_one()
        return {
            'plan_kind': 'consolidated', 'period': self.period, 'from_date': self.from_date,
            'to_date': self.to_date, 'program_id': self.program_id.id, 'state': 'submitted',
        }

    def _join_consolidated(self):
        """(superuser) This confirmed location plan comes as a consolidated plan
        of its own."""
        self.ensure_one()
        consolidated = self.with_context(planning_sync=True).create(self._consolidated_vals())
        self.with_context(planning_sync=True).consolidated_id = consolidated
        consolidated._rebuild_lines()
        consolidated._rename()
        consolidated.message_post(body=_('%s confirmed.', self._get_html_link()))
        self.message_post(body=_('Sent to the Planning Manager: %s.', consolidated._get_html_link()))

    def _rename(self):
        """(superuser) A consolidated plan's proposed name follows its locations."""
        for plan in self.with_context(planning_sync=True):
            plan.name = plan._default_name()

    def action_consolidate(self):
        """Manager, on the selected consolidated plans: merge them into the
        oldest one. Same program only, all still waiting for the Manager; the
        merged plan spans their dates (a Custom period when they differ)."""
        self._require(MANAGER, _('consolidate plans'))
        plans = self.sudo()
        if len(plans) < 2:
            raise UserError(_('Select at least two consolidated plans to consolidate.'))
        self._require_kind('consolidated')
        if any(plan.legacy for plan in plans):
            raise UserError(_('Old plans cannot be consolidated.'))
        programs = plans.program_id
        if len(programs) != 1 or any(not plan.program_id for plan in plans):
            raise UserError(_('Only plans of the same program can be consolidated. Selected: %s.',
                              ', '.join(programs.mapped('name')) or _('no program')))
        waiting = dict(self._fields['state'].selection)
        for plan in plans:
            if plan.state not in CONSOLIDATE_STATES:
                raise UserError(_('%(plan)s is %(state)s: only plans waiting for the Manager can be consolidated.',
                                  plan=plan.display_name, state=waiting[plan.state]))
        target = plans.sorted(lambda p: (p.create_date, p.id))[0]
        others = plans - target
        start, end = min(plans.mapped('from_date')), max(plans.mapped('to_date'))
        same = len(set(plans.mapped('period'))) == 1 and len(set(plans.mapped('from_date'))) == 1 \
            and len(set(plans.mapped('to_date'))) == 1
        Sync = self.with_context(planning_sync=True)
        locations = others.location_plan_ids
        locations.with_context(planning_sync=True).write({'consolidated_id': target.id})
        vals = {'from_date': start, 'to_date': end}
        if not same:
            vals['period'] = 'custom'
        Sync.browse(target.id).write(vals)
        names = others.mapped('display_name')
        Sync.browse(others.ids).unlink()
        target._rebuild_lines()
        target._rename()
        target.message_post(body=_('Consolidated by %(user)s with: %(plans)s.', user=self.env.user.name,
                                   plans=', '.join(names)))
        for location in locations:
            location.message_post(body=_('Consolidated into %s.', target._get_html_link()))
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': target.id,
                'view_mode': 'form', 'target': 'current'}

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
                location.message_post(body=_('Approved by the HOD in %s: the approved quantities are set and '
                                             'locked. Transfers can start.', plan._get_html_link()))
        return True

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
                                     plans=', '.join(self.mapped('display_name')), reason=reason))
            if not cons.location_plan_ids:
                cons.with_context(planning_sync=True).unlink()
                continue
            cons._rebuild_lines()
            cons._rename()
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
        reset = {'approved_by_id': False, 'approved_on': False}
        locations.with_context(planning_sync=True).write(dict(reset, state='submitted'))
        self.with_context(planning_sync=True).write(dict(reset, state='manager'))
        for plan in self | locations:
            plan.message_post(body=_('Back to the HOD. Reason: %s', reason))

    def action_transfer(self):
        """Location plan approved: the lines with a Demand Qty go to its
        location (one transfer, from the warehouse holding the goods)."""
        self._require(USER, _('transfer'))
        self._require_kind('location')
        self._require_state(('approved',), _('transferred'))
        pickings = self.product_line_ids._transfer()
        if not pickings:
            raise UserError(_('Type a Demand Qty on the lines to send.'))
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
        """The next location plan of the same location, program and period
        (start = end + 1 day); its lines are filled from the trend."""
        self.ensure_one()
        self._require(USER, _('create plans'))
        self._require_kind('location')
        start = self.to_date + timedelta(days=1)
        vals = {'period': self.period, 'from_date': start,
                'location_dest_id': self.location_dest_id.id, 'program_id': self.program_id.id}
        if self.period == 'custom':
            # the same number of days
            vals['to_date'] = start + timedelta(days=self._days() - 1)
        next_plan = self.create(vals)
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

    @api.model
    def _cron_refresh_drafts(self):
        """Every night: the Draft location plans read Avg. Used again, so a
        plan made ahead (by a schedule) follows what was used since. The
        quantities typed by hand are kept."""
        today = fields.Date.context_today(self)
        plans = self.sudo().search([('plan_kind', '=', 'location'), ('legacy', '=', False), ('state', '=', 'draft'),
                                    ('to_date', '>=', today)])
        for plan in plans:
            try:
                with self.env.cr.savepoint():
                    plan._fill_lines(refresh=True)
            except Exception:  # one plan must not stop the others
                _logger.exception('Planning: refreshing %s failed.', plan.display_name)
        if plans:
            _logger.info('Planning: %d draft plan(s) refreshed.', len(plans))
        return plans

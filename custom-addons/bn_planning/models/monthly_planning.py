import logging
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .planning_line import COUNTED, PERIOD_RANK
from .planning_program import PERIODS

_logger = logging.getLogger(__name__)

MANAGER = 'bn_planning.group_planning_manager'
FINANCE = 'bn_planning.group_planning_finance'
USER = 'bn_planning.group_planning_user'
# what may still change on a plan past Submitted (approval steps, links)
LOCKED_WRITABLE = {'state', 'first_approved_by_id', 'first_approved_on', 'approved_by_id', 'approved_on',
                   'closed_on', 'message_main_attachment_id', 'activity_ids'}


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
    _name = 'monthly.planning'
    _description = 'Plan'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'from_date desc, id desc'

    name = fields.Char(string='Name', tracking=True, copy=False,
                       help='Proposed from the period, start date and Branch / Site when left empty.')
    period = fields.Selection(PERIODS, string='Period', required=True, default='monthly', tracking=True)
    from_date = fields.Date(string='Start Date', required=True, tracking=True,
                            default=lambda self: fields.Date.context_today(self) + timedelta(days=1))
    to_date = fields.Date(string='End Date', compute='_compute_to_date', store=True, readonly=True, tracking=True,
                          help='Computed from the period and start date.')
    warehouse_id = fields.Many2one('stock.warehouse', string='Warehouse', required=True, tracking=True,
                                   default=lambda self: self._default_warehouse(),
                                   help="The Branch / Site of the plan is its warehouse's. Only the warehouses "
                                        "of your Branches / Sites are offered (Branch / Site rules).")
    planning_type_id = fields.Many2one('planning.type', string='Planning Type', tracking=True,
                                       help='Fills the programs of the plan.')
    program_ids = fields.Many2many('planning.program', 'monthly_planning_program_rel', 'plan_id', 'program_id',
                                   string='Programs', tracking=True,
                                   help='The programs this plan covers. Empty: all programs.')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('finance', 'Finance Approval'),
        ('approved', 'Approved'),
        ('closed', 'Closed'),
    ], string='Status', default='draft', required=True, tracking=True, copy=False, index=True)

    line_ids = fields.One2many('planning.line', 'plan_id', string='Lines')
    manual_line_ids = fields.One2many('planning.line', 'plan_id', string='Manual Lines',
                                      domain=[('is_auto', '=', False)])
    auto_line_ids = fields.One2many('planning.line', 'plan_id', string='Program Lines',
                                    domain=[('is_auto', '=', True)])
    child_plan_ids = fields.Many2many('monthly.planning', compute='_compute_child_plan_ids',
                                      string='Shorter Plans Inside',
                                      help='The daily and weekly plans of the same Branch / Site inside this one: '
                                           'their lines are counted there, not here.')

    location_dest_id = fields.Many2one('stock.location', string='Destination Location',
                                       domain="[('usage', '=', 'internal')]",
                                       help='Where the goods of the manual lines go (internal transfer).')
    source_location_id = fields.Many2one('stock.location', string='Source Location',
                                         domain="[('usage', '=', 'internal')]",
                                         help='Where the goods are taken from for the internal transfer.')

    created_by = fields.Many2one('res.users', string='Created By', default=lambda self: self.env.user,
                                 readonly=True, copy=False)
    submitted_by_id = fields.Many2one('res.users', string='Submitted By', readonly=True, copy=False)
    first_approved_by_id = fields.Many2one('res.users', string='Programs Head Approval', readonly=True, copy=False)
    first_approved_on = fields.Datetime(readonly=True, copy=False)
    approved_by_id = fields.Many2one('res.users', string='Approved By', readonly=True, copy=False)
    approved_on = fields.Datetime(string='Approved On', readonly=True, copy=False)
    closed_on = fields.Date(readonly=True, copy=False)

    line_count = fields.Integer(compute='_compute_totals')
    tentative_count = fields.Integer('Tentative Lines', compute='_compute_totals')
    overdue_count = fields.Integer('Overdue Lines', compute='_compute_totals')
    planned_amount = fields.Float('Planned (frozen)', compute='_compute_totals')
    current_amount = fields.Float('Current', compute='_compute_totals')
    variance_amount = fields.Float('Variance', compute='_compute_totals')
    done_amount = fields.Float('Actual (Done)', compute='_compute_totals')
    cash_out = fields.Float('Cash Out', compute='_compute_totals')
    cash_in = fields.Float('Cash In', compute='_compute_totals')
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id, readonly=True)

    # ── defaults ───────────────────────────────────────────────────────────
    @api.model
    def _default_warehouse(self):
        try:
            return self.env['stock.warehouse']._warehouse_for(user=self.env.user)
        except UserError:
            return self.env['stock.warehouse']

    @api.depends('period', 'from_date')
    def _compute_to_date(self):
        for plan in self:
            plan.to_date = period_end(plan.period, plan.from_date)

    @api.onchange('warehouse_id')
    def _onchange_warehouse_id(self):
        stock = self.warehouse_id.lot_stock_id
        if stock:
            self.source_location_id = stock
            self.location_dest_id = stock

    @api.onchange('planning_type_id')
    def _onchange_planning_type_id(self):
        if self.planning_type_id:
            self.program_ids = self.planning_type_id.program_ids

    @api.onchange('program_ids')
    def _onchange_program_ids(self):
        periods = set(self.program_ids.mapped('default_period'))
        if len(periods) == 1 and self.state == 'draft' and not self._origin.id:
            self.period = periods.pop()

    @api.depends('node_id', 'from_date', 'to_date', 'period')
    def _compute_child_plan_ids(self):
        for plan in self:
            if not plan.node_id or not plan.from_date or not plan.to_date or plan.period == 'daily':
                plan.child_plan_ids = False
                continue
            shorter = [p for p, rank in PERIOD_RANK.items() if rank < PERIOD_RANK[plan.period]]
            plan.child_plan_ids = self.search([
                ('id', '!=', plan._origin.id or 0), ('node_id', '=', plan.node_id.id), ('period', 'in', shorter),
                ('from_date', '>=', plan.from_date), ('to_date', '<=', plan.to_date)])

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
                                    if plan.state in ('approved', 'closed') else 0.0)
            plan.done_amount = sum(lines.mapped('done_amount'))
            plan.cash_out = sum(counted.filtered(lambda l: l.kind == 'cash' and l.direction == 'out').mapped('amount'))
            plan.cash_in = sum(counted.filtered(lambda l: l.kind == 'cash' and l.direction == 'in').mapped('amount'))

    def _compute_display_name(self):
        for plan in self:
            plan.display_name = plan.name or plan._default_name()

    def _default_name(self):
        self.ensure_one()
        label = dict(self._fields['period'].selection).get(self.period, '')
        start = self.from_date.strftime('%d %b %Y') if self.from_date else ''
        node = self.warehouse_id.node_id.name or self.warehouse_id.name or ''
        return ' '.join(part for part in (label, _('plan'), start, '·' if node else '', node) if part)

    # ── checks ─────────────────────────────────────────────────────────────
    @api.constrains('node_id', 'warehouse_id')
    def _check_node(self):
        if self.env.context.get('planning_migration'):
            return
        for plan in self:
            if not plan.node_id:
                raise ValidationError(_('The warehouse %s has no Branch / Site: set it on the warehouse first.',
                                        plan.warehouse_id.display_name))

    @api.constrains('period', 'from_date', 'node_id', 'program_ids', 'state')
    def _check_overlap(self):
        # old plans overlapping each other are kept as they are by the upgrade
        if self.env.context.get('planning_migration'):
            return
        for plan in self:
            others = self.sudo().search([
                ('id', '!=', plan.id), ('node_id', '=', plan.node_id.id), ('period', '=', plan.period),
                ('from_date', '<=', plan.to_date), ('to_date', '>=', plan.from_date)])
            others = others.filtered(lambda o: not plan.program_ids or not o.program_ids
                                     or plan.program_ids & o.program_ids)
            if others:
                raise ValidationError(_(
                    '%(branch)s already has a %(period)s plan on these days: %(plans)s. Plans of the same period '
                    'cannot overlap (a week inside a month can).',
                    branch=plan.node_id.display_name,
                    period=dict(self._fields['period'].selection)[plan.period].lower(),
                    plans=', '.join('%s (%s → %s)' % (o.display_name, o.from_date, o.to_date) for o in others)))

    @api.constrains('from_date')
    def _check_no_backdate(self):
        if self.env.context.get('planning_migration'):
            return
        today = fields.Date.context_today(self)
        for plan in self:
            if plan.state == 'draft' and plan.from_date and plan.to_date < today:
                raise ValidationError(_('A plan cannot end in the past (%s).', plan.to_date))

    # ── CRUD ───────────────────────────────────────────────────────────────
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            warehouse = self.env['stock.warehouse'].browse(vals.get('warehouse_id'))
            if warehouse:
                # the Branch / Site is the warehouse's, known at once
                if warehouse.node_id:
                    vals.setdefault('node_id', warehouse.node_id.id)
                vals.setdefault('source_location_id', warehouse.lot_stock_id.id)
                vals.setdefault('location_dest_id', warehouse.lot_stock_id.id)
            if vals.get('planning_type_id') and 'program_ids' not in vals:
                vals['program_ids'] = [(6, 0, self.env['planning.type'].browse(vals['planning_type_id']).program_ids.ids)]
        plans = super().create(vals_list)
        for plan in plans.filtered(lambda p: not p.name):
            plan.name = plan._default_name()
        if not self.env.context.get('planning_migration'):
            plans._collect_lines()
        return plans

    def write(self, vals):
        if not self.env.context.get('planning_sync') and not self.env.context.get('planning_migration'):
            for plan in self:
                if plan.state == 'closed' and set(vals) - {'message_main_attachment_id', 'activity_ids'}:
                    raise UserError(_('The plan %s is closed: it is read-only.', plan.display_name))
                if plan.state in ('finance', 'approved') and set(vals) - LOCKED_WRITABLE - {'name'}:
                    raise UserError(_('The plan %s is approved (or awaiting Finance): a Planning Manager sets it '
                                      'back to Draft to change it.', plan.display_name))
                if plan.state == 'submitted' and set(vals) & {'period', 'from_date', 'warehouse_id', 'program_ids',
                                                               'planning_type_id'}:
                    raise UserError(_('The plan %s is submitted: its period, dates, warehouse and programs are '
                                      'changed in Draft.', plan.display_name))
        moved = set(vals) & {'period', 'from_date', 'warehouse_id', 'program_ids', 'planning_type_id'}
        if vals.get('planning_type_id') and 'program_ids' not in vals:
            vals['program_ids'] = [(6, 0, self.env['planning.type'].browse(vals['planning_type_id']).program_ids.ids)]
        res = super().write(vals)
        if moved:
            self._check_manual_lines_inside()
            self._collect_lines(reassign_own=True)
        return res

    def _check_manual_lines_inside(self):
        for plan in self:
            plan.manual_line_ids._check_manual_line()

    def unlink(self):
        for plan in self:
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

    # ── lines ──────────────────────────────────────────────────────────────
    def _collect_lines(self, reassign_own=False):
        """The automatic lines this plan covers join it (unassigned ones, and
        those of a longer plan not yet approved); with reassign_own, its own
        lines no longer covered move to their right plan."""
        Line = self.env['planning.line'].sudo().with_context(active_test=False)
        for plan in self:
            if plan.state == 'closed' or not plan.node_id:
                continue
            domain = [('is_auto', '=', True), ('node_id', '=', plan.node_id.id),
                      ('date', '>=', plan.from_date), ('date', '<=', plan.to_date)]
            if plan.program_ids:
                domain.append(('program_id', 'in', plan.program_ids.ids))
            lines = Line.search(domain)
            if reassign_own:
                lines |= Line.search([('plan_id', '=', plan.id), ('is_auto', '=', True)])
            lines._assign_plans()

    def action_refresh(self):
        """Re-check the program lines of this plan's Branch / Site."""
        for plan in self:
            self.env['planning.line']._resync(node=plan.node_id)
            plan._collect_lines(reassign_own=True)
        return True

    # ── approval ───────────────────────────────────────────────────────────
    def _require(self, group, action):
        if not self.env.su and not self.env.user.has_group(group):
            raise AccessError(_('You are not allowed to %s.', action))

    def _require_state(self, states, action):
        for plan in self:
            if plan.state not in states:
                raise UserError(_('%(plan)s cannot be %(action)s: it is %(state)s.', plan=plan.display_name,
                                  action=action, state=dict(self._fields['state'].selection)[plan.state]))

    def action_submit(self):
        self._require(USER, _('submit plans'))
        self._require_state(('draft',), _('submitted'))
        for plan in self:
            if plan.to_date < fields.Date.context_today(self):
                raise UserError(_('%s has ended: it cannot be submitted.', plan.display_name))
            plan.write({'state': 'submitted', 'submitted_by_id': self.env.uid})
        return True

    def action_approve(self):
        """Branch manager (Planning Manager): approves a daily or weekly plan
        (a daily one straight from Draft), gives the first approval of a
        monthly plan (then Finance)."""
        self._require(MANAGER, _('approve plans'))
        for plan in self:
            allowed = ('draft', 'submitted') if plan.period == 'daily' else ('submitted',)
            plan._require_state(allowed, _('approved'))
            vals = {'first_approved_by_id': self.env.uid, 'first_approved_on': fields.Datetime.now()}
            if plan.period == 'monthly':
                vals['state'] = 'finance'
                plan.write(vals)
            else:
                plan.write(vals)
                plan._final_approve()
        return True

    def action_finance_approve(self):
        self._require(FINANCE, _('give the Finance approval'))
        self._require_state(('finance',), _('approved by Finance'))
        for plan in self:
            plan._final_approve()
        return True

    def _final_approve(self):
        """Approved: the figures of every counted line are frozen."""
        self.ensure_one()
        Line = self.env['planning.line'].sudo().with_context(planning_sync=True)
        for line in Line.browse(self.line_ids.ids):
            counted = line.status in COUNTED
            line.write({'frozen': counted, 'planned_qty': line.quantity if counted else 0.0,
                        'planned_amount': line.amount if counted else 0.0})
        self.write({'state': 'approved', 'approved_by_id': self.env.uid, 'approved_on': fields.Datetime.now()})

    def action_reset_draft_wizard(self):
        self._require(MANAGER, _('set plans back to Draft'))
        self._require_state(('submitted', 'finance', 'approved'), _('set back to Draft'))
        return {
            'type': 'ir.actions.act_window', 'name': _('Back to Draft'), 'res_model': 'planning.reset.wizard',
            'view_mode': 'form', 'target': 'new', 'context': {'default_plan_ids': [(6, 0, self.ids)]},
        }

    def _reset_draft(self, reason):
        self._require(MANAGER, _('set plans back to Draft'))
        self._require_state(('submitted', 'finance', 'approved'), _('set back to Draft'))
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_('Please give the reason.'))
        Line = self.env['planning.line'].sudo().with_context(planning_sync=True)
        for plan in self:
            Line.browse(plan.line_ids.ids).write({'frozen': False, 'planned_qty': 0.0, 'planned_amount': 0.0})
            plan.with_context(planning_sync=True).write({
                'state': 'draft', 'first_approved_by_id': False, 'first_approved_on': False,
                'approved_by_id': False, 'approved_on': False})
            plan.message_post(body=_('Set back to Draft. Reason: %s', reason))
        return True

    # ── copy to next period ────────────────────────────────────────────────
    def action_copy_next(self):
        """The next plan (start = end + 1 day), same Branch / Site, warehouse,
        locations and programs, with the manual lines moved forward. Program
        lines are never copied: they join it from their programs."""
        self.ensure_one()
        self._require(USER, _('create plans'))
        start = self.to_date + timedelta(days=1)
        next_plan = self.create({
            'period': self.period, 'from_date': start, 'warehouse_id': self.warehouse_id.id,
            'planning_type_id': self.planning_type_id.id, 'program_ids': [(6, 0, self.program_ids.ids)],
            'source_location_id': self.source_location_id.id, 'location_dest_id': self.location_dest_id.id,
        })
        end = next_plan.to_date
        lines = []
        for line in self.manual_line_ids.filtered(lambda l: l.status != 'cancelled'):
            date = start + timedelta(days=(line.date - self.from_date).days)
            lines.append({
                'plan_id': next_plan.id, 'program_id': line.program_id.id, 'date': min(date, end),
                'product_id': line.product_id.id, 'quantity': line.quantity, 'location_id': line.location_id.id,
                'description': line.description, 'partner_id': line.partner_id.id,
            })
        self.env['planning.line'].create(lines)
        next_plan.message_post(body=_('Copied from %s.', self._get_html_link()))
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': next_plan.id,
                'view_mode': 'form', 'target': 'current'}

    # ── buttons opening lists / wizards ────────────────────────────────────
    def action_open_import_wizard(self):
        self.ensure_one()
        self._require_state(('draft', 'submitted'), _('changed'))
        return {
            'type': 'ir.actions.act_window', 'name': _('Import Plan Lines from Excel'),
            'res_model': 'import.monthly.planning.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_monthly_planning_id': self.id},
        }

    def action_shortfall(self):
        """Goods shortfall of the plan → Purchase Requisition."""
        self.ensure_one()
        lines = self.line_ids.filtered(lambda l: l.kind == 'goods' and l.status == 'planned' and l.product_id)
        if not lines:
            raise UserError(_('No planned goods in %s.', self.display_name))
        mode = 'difference' if lines.filtered(lambda l: l.purchase_requisition_ids or l._open_supply_pickings()) \
            else 'full'
        return lines._open_pr_wizard(mode)

    def action_open_lines(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Lines of %s', self.display_name),
            'res_model': 'planning.line', 'view_mode': 'tree,pivot,graph,form',
            'domain': [('plan_id', '=', self.id)],
            'context': dict({'default_plan_id': self.id},
                            **({'search_default_%s' % self.env.context['planning_filter']: 1}
                               if self.env.context.get('planning_filter') else {})),
        }

    # ── daily jobs ─────────────────────────────────────────────────────────
    @api.model
    def _cron_close_plans(self):
        """A plan closes itself the day after its end date."""
        today = fields.Date.context_today(self)
        plans = self.sudo().search([('state', '!=', 'closed'), ('to_date', '<', today)])
        plans.with_context(planning_sync=True).write({'state': 'closed', 'closed_on': today})
        if plans:
            _logger.info('Planning: %d plan(s) closed.', len(plans))
        return plans

    def _create_internal_transfer(self, lines):
        """One internal transfer per destination for the manual goods lines of
        this plan. Returns the pickings."""
        self.ensure_one()
        Picking = self.env['stock.picking']
        pickings = Picking
        picking_type = self.warehouse_id._program_type('planning') if self.warehouse_id else False
        src = self.source_location_id or self.warehouse_id.lot_stock_id
        if not picking_type or not src:
            _logger.warning('Planning: plan %s has no operation type or source location: no transfer.',
                            self.display_name)
            return pickings
        Line = self.env['planning.line'].sudo().with_context(planning_sync=True)
        by_dest = {}
        for line in lines:
            dest = line.location_id or self.location_dest_id
            if dest and dest != src:
                by_dest.setdefault(dest, Line)
                by_dest[dest] |= line
        for dest, dest_lines in by_dest.items():
            picking = Picking.create({
                'picking_type_id': picking_type.id, 'location_id': src.id, 'location_dest_id': dest.id,
                'origin': _('Plan: %s', self.display_name), 'scheduled_date': fields.Datetime.now(),
                'move_ids': [(0, 0, {
                    'name': line.product_id.display_name, 'product_id': line.product_id.id,
                    'product_uom_qty': line.quantity, 'product_uom': line.product_id.uom_id.id,
                    'location_id': src.id, 'location_dest_id': dest.id, 'picking_type_id': picking_type.id,
                }) for line in dest_lines.sorted(lambda l: (l.product_id.display_name or '', l.date))],
            })
            dest_lines.write({'transfer_picking_id': picking.id})
            pickings |= picking
        return pickings

    @api.model
    def _cron_generate_internal_transfers(self):
        """Daily: the manual goods lines of the approved plans ending tomorrow
        (or today, if a run was missed) get their internal transfer."""
        tomorrow = fields.Date.context_today(self) + timedelta(days=1)
        plans = self.sudo().search([('state', '=', 'approved'), ('to_date', '<=', tomorrow)])
        created = 0
        for plan in plans:
            lines = plan.manual_line_ids.filtered(
                lambda l: l.kind == 'goods' and l.status == 'planned' and l.product_id and l.quantity > 0
                and not l.transfer_picking_id)
            if not lines:
                continue
            try:
                with self.env.cr.savepoint():
                    created += len(plan._create_internal_transfer(lines))
            except Exception:
                _logger.exception('Planning: the transfer of plan %s could not be created.', plan.display_name)
        _logger.info('Planning: %d internal transfer(s) created.', created)


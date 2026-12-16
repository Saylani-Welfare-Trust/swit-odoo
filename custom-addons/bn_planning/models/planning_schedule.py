import logging
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .monthly_planning import MANAGER, period_end
from .planning_program import PERIODS

_logger = logging.getLogger(__name__)

WEEKDAYS = [('0', 'Monday'), ('1', 'Tuesday'), ('2', 'Wednesday'), ('3', 'Thursday'),
            ('4', 'Friday'), ('5', 'Saturday'), ('6', 'Sunday')]
# how many plans ahead a new schedule keeps ready, per period
DEFAULT_AHEAD = {'daily': 7, 'weekly': 2, 'monthly': 1}
MAX_AHEAD = {'daily': 31, 'weekly': 8, 'monthly': 3}


class PlanningSchedule(models.Model):
    """A standing order for plans: "a weekly Welfare plan for these Branches /
    Sites, starting on Mondays". Each day it creates the location plans of the
    coming periods that do not exist yet (one per location and program), with
    their forecast filled, ready for the locations to confirm."""
    _name = 'planning.schedule'
    _inherit = ['mail.thread']
    _description = 'Plan Schedule'
    _order = 'sequence, id'

    name = fields.Char(compute='_compute_name', store=True, readonly=False, precompute=True, required=True,
                       tracking=True,
                       help='Proposed from the period and programs; you may change it.')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True, tracking=True)
    period = fields.Selection(PERIODS, string='Plan Every', required=True, default='monthly', tracking=True,
                              help='Daily: one plan per day. Weekly: one plan per 7 days. '
                                   'Monthly: one plan per month.')
    location_ids = fields.Many2many('stock.location', 'planning_schedule_location_rel', 'schedule_id',
                                    'location_id', string='Locations', required=True,
                                    domain="[('usage', '=', 'internal')]",
                                    help='One location plan is created for each location (and program); the '
                                         "plan's Branch / Site and warehouse are the location's.")
    planning_type_id = fields.Many2one('planning.type', string='Planning Type', tracking=True,
                                       help='Fills the programs.')
    program_ids = fields.Many2many('planning.program', 'planning_schedule_program_rel', 'schedule_id',
                                   'program_id', string='Programs', tracking=True,
                                   help='One location plan per program. Empty: every program.')
    weekday = fields.Selection(WEEKDAYS, string='Week Starts On', default='0', tracking=True,
                               help='The first day of each weekly plan.')
    month_day = fields.Integer(string='Month Starts On Day', default=1, tracking=True,
                               help='The first day of each monthly plan (1 to 28).')
    periods_ahead = fields.Integer(string='Plans Ready Ahead', default=1, tracking=True,
                                   help='How many plans are kept ready, the current one included: '
                                        'e.g. 7 daily plans = this week.')

    plan_ids = fields.One2many('monthly.planning', 'schedule_id', string='Plans')
    plan_count = fields.Integer(compute='_compute_plan_count')
    upcoming = fields.Text(string='Next Plans', compute='_compute_upcoming',
                           help='The plans this schedule keeps ready from today.')
    last_run = fields.Datetime(readonly=True, copy=False)
    last_result = fields.Text(readonly=True, copy=False)

    _sql_constraints = [
        ('periods_ahead_positive', 'CHECK(periods_ahead > 0)', 'Keep at least one plan ready.'),
    ]

    # ── computes / onchanges ───────────────────────────────────────────────
    @api.depends('period', 'program_ids', 'planning_type_id')
    def _compute_name(self):
        labels = dict(PERIODS)
        for schedule in self:
            what = (schedule.planning_type_id.name
                    or ', '.join(schedule.program_ids.mapped('name')) or _('All programs'))
            schedule.name = _('%(period)s plan: %(what)s', period=labels.get(schedule.period, ''), what=what)

    def _compute_plan_count(self):
        data = self.env['monthly.planning']._read_group(
            [('schedule_id', 'in', self.ids)], ['schedule_id'], ['__count'])
        counts = {schedule.id: count for schedule, count in data}
        for schedule in self:
            schedule.plan_count = counts.get(schedule.id, 0)

    @api.depends('period', 'weekday', 'month_day', 'periods_ahead')
    def _compute_upcoming(self):
        today = fields.Date.context_today(self)
        for schedule in self:
            if not schedule.period or schedule.periods_ahead < 1 or not 1 <= schedule.month_day <= 28:
                schedule.upcoming = False
                continue
            starts = schedule._starts(today)
            lines = ['%s → %s' % (s.strftime('%a %d %b %Y'), period_end(schedule.period, s).strftime('%a %d %b %Y'))
                     for s in starts[:10]]
            if len(starts) > 10:
                lines.append(_('… and %s more', len(starts) - 10))
            schedule.upcoming = '\n'.join(lines)

    @api.onchange('period')
    def _onchange_period(self):
        self.periods_ahead = DEFAULT_AHEAD.get(self.period, 1)

    @api.onchange('planning_type_id')
    def _onchange_planning_type_id(self):
        if self.planning_type_id:
            self.program_ids = self.planning_type_id.program_ids

    @api.constrains('month_day', 'periods_ahead', 'period', 'program_ids')
    def _check_values(self):
        for schedule in self:
            refused = schedule.program_ids.filtered(lambda p: schedule.period not in p._allowed_periods())
            if refused:
                raise ValidationError(_('%(programs)s cannot be planned %(period)s (Configuration › Planning '
                                        'Setup).', programs=', '.join(refused.mapped('name')),
                                        period=dict(PERIODS)[schedule.period].lower()))
            if not 1 <= schedule.month_day <= 28:
                raise ValidationError(_('A month starts on a day from 1 to 28 (every month has it).'))
            limit = MAX_AHEAD[schedule.period]
            if schedule.periods_ahead > limit:
                raise ValidationError(_('At most %(n)s %(period)s plans can be kept ready ahead.',
                                        n=limit, period=dict(PERIODS)[schedule.period].lower()))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('planning_type_id') and 'program_ids' not in vals:
                vals['program_ids'] = [(6, 0, self.env['planning.type'].browse(
                    vals['planning_type_id']).program_ids.ids)]
            if 'periods_ahead' not in vals and 'default_periods_ahead' not in self.env.context:
                period = vals.get('period') or self.env.context.get('default_period') or 'monthly'
                vals['periods_ahead'] = DEFAULT_AHEAD.get(period, 1)
        return super().create(vals_list)

    # ── dates ──────────────────────────────────────────────────────────────
    def _first_start(self, today):
        """Start of the period that contains ``today``."""
        self.ensure_one()
        if self.period == 'daily':
            return today
        if self.period == 'weekly':
            return today - timedelta(days=(today.weekday() - int(self.weekday or 0)) % 7)
        start = today.replace(day=self.month_day)
        return start if start <= today else start - relativedelta(months=1)

    def _starts(self, today):
        """Start dates of the plans kept ready: the current period and the next ones."""
        self.ensure_one()
        start = self._first_start(today)
        starts = []
        for n in range(self.periods_ahead):
            if self.period == 'daily':
                starts.append(start + timedelta(days=n))
            elif self.period == 'weekly':
                starts.append(start + timedelta(weeks=n))
            else:
                starts.append(start + relativedelta(months=n))
        return starts

    # ── plan creation ──────────────────────────────────────────────────────
    def _programs(self):
        """The programs of the plans: those chosen, else every active one that
        is planned on this schedule's period."""
        self.ensure_one()
        return self.program_ids or self.env['planning.program'].sudo().search([]).filtered(
            lambda p: self.period in p._allowed_periods())

    def _clashing_plan(self, node, start, program):
        """A location plan of the same Branch / Site, period and program on
        these days (the overlap rule of plans), or False."""
        self.ensure_one()
        Plan = self.env['monthly.planning'].sudo()
        end = period_end(self.period, start)
        plans = Plan.search([('node_id', '=', node.id), ('period', '=', self.period),
                             ('plan_kind', '=', 'location'), ('legacy', '=', False),
                             ('from_date', '<=', end), ('to_date', '>=', start)])
        return plans.filtered(lambda p: not p.program_ids or program in p.program_ids)[:1]

    def _create_plans(self, today=None):
        """Create the missing plans of these schedules. Returns the new plans;
        writes a short result on each schedule."""
        today = today or fields.Date.context_today(self)
        Plan = self.env['monthly.planning'].sudo()
        created = Plan
        for schedule in self.sudo():
            if not schedule.active:
                continue
            new, notes = Plan, []
            for location in schedule.location_ids:
                node = Plan._node_of(location)
                if not node:
                    notes.append(_('%s has no Branch / Site: skipped.', location.display_name))
                    continue
                for start in schedule._starts(today):
                    for program in schedule._programs():
                        clash = schedule._clashing_plan(node, start, program)
                        if clash:
                            if clash.schedule_id != schedule:
                                notes.append(_('%(loc)s %(date)s: %(plan)s already plans these days.',
                                               loc=location.display_name, date=start, plan=clash.display_name))
                            continue
                        new |= Plan.create({
                            'period': schedule.period, 'from_date': start, 'location_dest_id': location.id,
                            'program_id': program.id, 'schedule_id': schedule.id,
                        })
            for plan in new:
                plan.message_post(body=_('Created by the schedule %s.', schedule._get_html_link()))
            summary = _('%s plan(s) created.', len(new))
            # the run log is not a change of the schedule: no chatter entry
            schedule.with_context(tracking_disable=True).write({'last_run': fields.Datetime.now(),
                            'last_result': '\n'.join([summary] + notes)})
            created |= new
        return created

    def action_create_plans(self):
        if not self.env.su and not self.env.user.has_group(MANAGER):
            raise AccessError(_('Only a Planning Manager runs plan schedules.'))
        plans = self._create_plans()
        message = '\n'.join(s.last_result for s in self if s.last_result)
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'title': _('Plan Schedule'), 'message': message or _('Nothing to create.'),
            'type': 'success' if plans else 'info', 'sticky': False,
            'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}

    def action_view_plans(self):
        return {'type': 'ir.actions.act_window', 'name': _('Plans'), 'res_model': 'monthly.planning',
                'view_mode': 'tree,form', 'domain': [('schedule_id', 'in', self.ids)],
                'context': {'create': False}}

    @api.model
    def _cron_create_plans(self):
        plans = self.search([])._create_plans()
        if plans:
            _logger.info('Planning: %d plan(s) created by schedules.', len(plans))
        return plans


class MonthlyPlanning(models.Model):
    _inherit = 'monthly.planning'

    schedule_id = fields.Many2one('planning.schedule', string='Created by Schedule', readonly=True, copy=False,
                                  index='btree_not_null', ondelete='set null')

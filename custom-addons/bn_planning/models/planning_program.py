from odoo import _, api, fields, models
from odoo.exceptions import UserError

PERIODS = [('daily', 'Daily'), ('weekly', 'Weekly'), ('monthly', 'Monthly')]


class PlanningProgram(models.Model):
    """A program the plans cover: an automatic one (its lines come from the
    program's own documents) or a manual one (planners enter its lines)."""
    _name = 'planning.program'
    _description = 'Planning Program'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, readonly=True,
                       help='Technical key: the source of the automatic lines and the sheet of the Excel import.')
    kind = fields.Selection([('auto', 'Automatic (from the program)'), ('manual', 'Manual (entered by planners)')],
                            required=True, readonly=True, default='manual')
    sequence = fields.Integer(default=10)
    default_period = fields.Selection(
        PERIODS, string='Usual Period', default='monthly', required=True,
        help='The period proposed for a new plan limited to this program.')
    active = fields.Boolean(default=True)
    source_location_id = fields.Many2one(
        'stock.location', string='Supplied From', domain="[('usage', '=', 'internal')]",
        help='The central store the consolidated plans of this program send their goods from. Empty: the '
             'stock of the warehouse of the first location plan.')

    line_count = fields.Integer('Plan Lines', compute='_compute_counts')
    schedule_count = fields.Integer('Schedules', compute='_compute_counts')
    waiting_count = fields.Integer('Waiting for a Plan', compute='_compute_counts',
                                   help='Open program lines with no plan covering their date and Branch / Site yet.')
    how_it_works = fields.Text(compute='_compute_how_it_works')

    _sql_constraints = [('code_unique', 'unique(code)', 'A program code is used once.')]

    def _compute_counts(self):
        Line = self.env['planning.line']
        lines = dict(Line._read_group([('program_id', 'in', self.ids)], ['program_id'], ['__count']))
        waiting = dict(Line._read_group(self._waiting_domain(), ['program_id'], ['__count']))
        Schedule = self.env['planning.schedule']
        for program in self:
            program.line_count = lines.get(program, 0)
            program.waiting_count = waiting.get(program, 0)
            # a schedule without programs covers them all
            program.schedule_count = Schedule.search_count(
                ['|', ('program_ids', '=', False), ('program_ids', 'in', program.ids)])

    @api.depends('kind', 'name', 'default_period')
    def _compute_how_it_works(self):
        for program in self:
            if program.kind == 'auto':
                program.how_it_works = _(
                    'Automatic: every %(name)s document of a Branch / Site makes its own program lines, on the '
                    'date it is due. A location plan of %(name)s forecasts its products from them: approved '
                    'lines due in its period, those waiting for approval, and approved lines of earlier periods '
                    'not given out yet; less the stock on hand at its location. Cash lines are not planned: '
                    'they are in the Cash Forecast.', name=program.name)
            else:
                program.how_it_works = _(
                    'Manual: a location plan of %(name)s forecasts each product from the average transferred '
                    'in its last 3 plans of the same period; the location adds products and types the '
                    'quantities, or imports them from Excel.', name=program.name)

    def action_view_lines(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Plan Lines: %s', self.name),
                'res_model': 'planning.line', 'view_mode': 'tree,form',
                'domain': [('program_id', '=', self.id)], 'context': {'create': False}}

    def _waiting_domain(self):
        # open program lines (not done or cancelled) no plan covers yet
        return [('program_id', 'in', self.ids), ('plan_id', '=', False), ('is_auto', '=', True),
                ('kind', '=', 'goods'), ('status', 'in', ('tentative', 'planned'))]

    def action_view_waiting(self):
        self.ensure_one()
        action = self.action_view_lines()
        action.update(name=_('Waiting for a Plan: %s', self.name), domain=self._waiting_domain())
        return action

    def action_view_schedules(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Plan Schedules'), 'res_model': 'planning.schedule',
                'view_mode': 'tree,form',
                'domain': ['|', ('program_ids', '=', False), ('program_ids', 'in', self.ids)],
                'context': {'default_program_ids': [(6, 0, self.ids)], 'default_period': self.default_period}}

    def action_new_schedule(self):
        """A new schedule for this program, at its usual period."""
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('New Plan Schedule'), 'res_model': 'planning.schedule',
                'view_mode': 'form', 'target': 'current',
                'context': {'default_program_ids': [(6, 0, self.ids)], 'default_period': self.default_period}}

    @api.ondelete(at_uninstall=False)
    def _unlink_except_used(self):
        if self.env['planning.line'].sudo().with_context(active_test=False).search_count(
                [('program_id', 'in', self.ids)], limit=1):
            raise UserError(_('A program with plan lines cannot be deleted: archive it instead.'))


class PlanningType(models.Model):
    """A set of manual programs: chosen on a plan, it fills the plan's program focus."""
    _name = 'planning.type'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Planning Type'
    _rec_name = 'name'

    name = fields.Char(string='Name', required=True, tracking=True)
    program_ids = fields.Many2many(
        'planning.program', 'planning_type_program_rel', 'type_id', 'program_id', string='Programs',
        help='The programs of the plans of this type. Empty: all programs.')

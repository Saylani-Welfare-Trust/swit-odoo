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

    _sql_constraints = [('code_unique', 'unique(code)', 'A program code is used once.')]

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

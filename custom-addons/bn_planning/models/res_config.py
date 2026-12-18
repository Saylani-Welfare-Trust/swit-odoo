from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


HELP_PERIODS = ('Avg. Used of a new plan = the average of what the location used in this many earlier periods of '
                'the same length (3 for monthly plans: the last 3 months).')
HELP_ADJUST = ('Added to (or, below 0, taken from) Avg. Used before On Hand is deducted: 10 = ask 10% more than '
               'the average.')
HELP_COVER = ('How many periods of use a plan asks for: Suggested = Avg. Used × (1 + Adjustment %) × Cover − On '
              'Hand. 1 = enough for the plan\'s own period; 2 = a period more in reserve.')
HELP_STORE = 'Where the planned goods are sent from to the locations.'


class ResCompany(models.Model):
    _inherit = 'res.company'

    planning_trend_periods = fields.Integer(
        'Periods to Average', default=3, help=HELP_PERIODS)
    planning_trend_adjust = fields.Float(
        'Adjustment (%)', default=0.0, help=HELP_ADJUST)
    planning_cover_periods = fields.Integer('Cover (periods)', default=1, help=HELP_COVER)
    planning_source_location_id = fields.Many2one(
        'stock.location', string='Central Store', domain="[('usage', '=', 'internal')]", help=HELP_STORE)

    @api.constrains('planning_trend_periods', 'planning_trend_adjust', 'planning_cover_periods')
    def _check_planning_settings(self):
        for company in self:
            if not 1 <= company.planning_trend_periods <= 12:
                raise ValidationError(_('Average from 1 to 12 earlier periods.'))
            if company.planning_trend_adjust <= -100:
                raise ValidationError(_('The adjustment must be above -100%.'))
            if not 1 <= company.planning_cover_periods <= 12:
                raise ValidationError(_('Cover from 1 to 12 periods.'))


class PlanningSettings(models.TransientModel):
    """Planning › Configuration › Settings: the few values the plans are made
    with, kept on the company. A Planning Manager changes them here (they
    need no rights on the company itself)."""
    _name = 'planning.settings'
    _description = 'Planning Settings'

    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, readonly=True,
                                 required=True)
    planning_trend_periods = fields.Integer(
        'Periods to Average', default=lambda self: self.env.company.planning_trend_periods or 3,
        help=HELP_PERIODS)
    planning_trend_adjust = fields.Float(
        'Adjustment (%)', default=lambda self: self.env.company.planning_trend_adjust,
        help=HELP_ADJUST)
    planning_cover_periods = fields.Integer(
        'Cover (periods)', default=lambda self: self.env.company.planning_cover_periods or 1, help=HELP_COVER)
    planning_source_location_id = fields.Many2one(
        'stock.location', string='Central Store', domain="[('usage', '=', 'internal')]",
        default=lambda self: self.env.company.sudo().planning_source_location_id,
        help=HELP_STORE)

    def action_save(self):
        self.ensure_one()
        if not self.env.su and not self.env.user.has_group('bn_planning.group_planning_manager'):
            raise AccessError(_('Only a Planning Manager changes the planning settings.'))
        self.company_id.sudo().write({
            'planning_trend_periods': self.planning_trend_periods,
            'planning_trend_adjust': self.planning_trend_adjust,
            'planning_cover_periods': self.planning_cover_periods,
            'planning_source_location_id': self.planning_source_location_id.id,
        })
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'title': _('Planning Settings'), 'message': _('Saved.'), 'type': 'success', 'sticky': False,
            'next': {'type': 'ir.actions.act_window_close'}}}

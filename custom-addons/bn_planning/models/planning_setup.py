from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


HELP_PERIODS = ('Avg. Used of a new plan = the average of what the location used in this many earlier periods of '
                'the same length (3 for monthly plans: the last 3 months).')
HELP_ADJUST = ('Added to (or, below 0, taken from) Avg. Used before On Hand is deducted: 10 = ask 10% more than '
               'the average.')
HELP_COVER = ('How many periods of use a plan asks for: Suggested = Avg. Used × (1 + Adjustment %) × Cover − On '
              'Hand. 1 = enough for the plan\'s own period; 2 = a period more in reserve.')


class PlanningSetup(models.Model):
    """Master Setup › Planning › Planning Setup: the few values the plans are
    made with, one record per company (the company itself is not changed).
    The store the goods are sent from is chosen on each Consolidated Plan."""
    _name = 'planning.setup'
    _inherit = ['mail.thread']
    _description = 'Planning Setup'
    _rec_name = 'company_id'

    company_id = fields.Many2one('res.company', required=True, readonly=True, ondelete='cascade',
                                 default=lambda self: self.env.company)
    trend_periods = fields.Integer('Periods to Average', default=3, required=True, tracking=True,
                                   help=HELP_PERIODS)
    trend_adjust = fields.Float('Adjustment (%)', default=0.0, tracking=True, help=HELP_ADJUST)
    cover_periods = fields.Integer('Cover (periods)', default=1, required=True, tracking=True, help=HELP_COVER)

    _sql_constraints = [
        ('company_unique', 'unique(company_id)', 'A company has one Planning Setup.'),
    ]

    @api.depends('company_id')
    def _compute_display_name(self):
        many = len(self.env.companies) > 1
        for setup in self:
            setup.display_name = _('Planning Setup (%s)', setup.company_id.name) if many else _('Planning Setup')

    @api.constrains('trend_periods', 'trend_adjust', 'cover_periods')
    def _check_values(self):
        for setup in self:
            if not 1 <= setup.trend_periods <= 12:
                raise ValidationError(_('Average from 1 to 12 earlier periods.'))
            if setup.trend_adjust <= -100:
                raise ValidationError(_('The adjustment must be above -100%.'))
            if not 1 <= setup.cover_periods <= 12:
                raise ValidationError(_('Cover from 1 to 12 periods.'))

    @api.model
    def _for_company(self, company=None):
        """The Planning Setup of the company (the current one by default),
        created with the default values when it has none. Read as superuser:
        every planning user's plans are made with it."""
        company = company or self.env.company
        Setup = self.sudo().with_context(active_test=False)
        setup = Setup.search([('company_id', '=', company.id)], limit=1)
        if not setup:
            setup = Setup.with_context(tracking_disable=True).create({'company_id': company.id})
        return setup

    @api.model
    def _ensure_all(self):
        for company in self.env['res.company'].sudo().search([]):
            self._for_company(company)

    @api.model
    def action_open(self):
        setup = self._for_company()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Planning Setup'),
            'res_model': 'planning.setup',
            'res_id': setup.id,
            'view_mode': 'form',
            'target': 'current',
        }

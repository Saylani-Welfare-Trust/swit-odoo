from odoo import api, fields, models


class PlanningResetWizard(models.TransientModel):
    """Send Back: the Planning Manager gives the reason (kept in the chatter).
    On a consolidated plan before the HOD, the location plans chosen go back
    to Draft (all when none is chosen)."""
    _name = 'planning.reset.wizard'
    _description = 'Plan: send back'

    plan_ids = fields.Many2many('monthly.planning', string='Plans', required=True)
    is_consolidated = fields.Boolean(compute='_compute_is_consolidated')
    location_plan_ids = fields.Many2many('monthly.planning', 'planning_reset_wizard_location_rel', 'wizard_id',
                                         'plan_id', string='Location Plans to Send Back',
                                         help='Empty: all the location plans of the consolidated plan.')
    available_location_plan_ids = fields.Many2many('monthly.planning', compute='_compute_is_consolidated')
    reason = fields.Text(required=True)

    @api.depends('plan_ids')
    def _compute_is_consolidated(self):
        for wizard in self:
            consolidated = wizard.plan_ids.filtered(lambda p: p.plan_kind == 'consolidated'
                                                    and p.state in ('submitted', 'manager'))
            wizard.is_consolidated = bool(consolidated)
            wizard.available_location_plan_ids = consolidated.location_plan_ids

    def action_confirm(self):
        self.ensure_one()
        self.plan_ids._reset_draft(self.reason, location_plans=self.location_plan_ids or None)
        return {'type': 'ir.actions.act_window_close'}

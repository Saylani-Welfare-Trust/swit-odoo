from odoo import fields, models


class PlanningResetWizard(models.TransientModel):
    """Back to Draft: the Planning Manager gives the reason (kept in the chatter)."""
    _name = 'planning.reset.wizard'
    _description = 'Plan: back to Draft'

    plan_ids = fields.Many2many('monthly.planning', string='Plans', required=True)
    reason = fields.Text(required=True)

    def action_confirm(self):
        self.ensure_one()
        self.plan_ids._reset_draft(self.reason)
        return {'type': 'ir.actions.act_window_close'}

from odoo import api, models

from .planning_line import SOURCES


class DeletedRecord(models.Model):
    """A document deleted with remarks (bn_soft_delete) is hidden, not removed:
    its plan lines follow it, and come back when it is restored."""
    _inherit = 'bn.deleted.record'

    @api.model_create_multi
    def create(self, vals_list):
        entries = super().create(vals_list)
        entries._planning_follow(deleted=True)
        return entries

    def write(self, vals):
        restored = self.filtered(lambda e: not e.restored) if vals.get('restored') else self.browse()
        res = super().write(vals)
        restored._planning_follow(deleted=False)
        return res

    def _planning_follow(self, deleted):
        # the deleted ids are cached: Soft Delete refreshes them only after
        # this step, which needs them now
        self.env.registry.clear_cache()
        Line = self.env['planning.line'].sudo().with_context(planning_sync=True, active_test=False)
        parents = {spec['parent'][0] for spec in SOURCES.values() if spec['parent']}
        for entry in self:
            model = entry.res_model
            if model not in self.env:
                continue
            record = self.env[model].sudo().with_context(active_test=False).browse(entry.res_id).exists()
            if not record:
                continue
            if model == 'monthly.planning':
                lines = Line.search([('plan_id', '=', record.id)])
                if deleted:
                    lines.filtered(lambda l: not l.is_auto).write({'active': False})
                    auto = lines.filtered('is_auto')
                    auto.write({'plan_id': False, 'frozen': False, 'planned_qty': 0.0, 'planned_amount': 0.0})
                    auto._assign_plans()
                else:
                    record._check_overlap()
                    lines.filtered(lambda l: not l.is_auto).write({'active': True})
                    record._collect_lines()
            elif model in SOURCES and model not in parents:
                Line._planning_sync(record)
            elif model in parents or model in SOURCES:
                Line._planning_sync_parents(record)


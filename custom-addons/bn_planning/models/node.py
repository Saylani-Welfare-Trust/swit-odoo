from odoo import api, models


class MonthlyPlanningNode(models.Model):
    _name = 'monthly.planning'
    _inherit = ['monthly.planning', 'node.document.mixin']

    @api.model
    def _node_sources(self):
        # the plan's Branch / Site is its warehouse's
        return super()._node_sources() + ['warehouse_id', 'location_dest_id', 'source_location_id']

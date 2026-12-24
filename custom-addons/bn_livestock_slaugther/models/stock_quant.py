from odoo import _, fields, models
from odoo.exceptions import UserError
from odoo.osv import expression


class StockQuant(models.Model):
    _inherit = 'stock.quant'

    # Livestock Stock report: the user's own Branches / Sites, whatever their
    # groups. The record rules let Settings administrators and Unrestricted
    # Custom Access see every location; the report keeps to what is assigned.
    in_user_branches = fields.Boolean(
        'In My Branches / Sites', store=False, search='_search_in_user_branches',
        help="In the locations of the current user's Branches / Sites (All Branches / Sites: every location).")

    def _search_in_user_branches(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            raise UserError(_('Operation not supported'))
        user = self.env.user.sudo()
        inside = operator == '=' and value or operator == '!=' and not value
        if user.all_nodes:
            return expression.TRUE_DOMAIN if inside else expression.FALSE_DOMAIN
        return [('location_id', 'in' if inside else 'not in', user.scope_location_ids.ids)]

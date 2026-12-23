"""The Dashboard app now opens for its "Menu" group: give it to the users who
have a dashboard, so nobody loses the app."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def give_menu(env):
    menu_group = env.ref('bn_dashboard.group_dashboard_menu', raise_if_not_found=False)
    category = env.ref('bn_dashboard.module_category_bn_dashboard', raise_if_not_found=False)
    if not (menu_group and category):
        return
    dashboards = env['res.groups'].search([('category_id', '=', category.id), ('id', '!=', menu_group.id)])
    users = dashboards.with_context(active_test=False).users.filtered(lambda u: not u.share)
    users -= menu_group.with_context(active_test=False).users
    if users:
        menu_group.write({'users': [(4, user.id) for user in users]})
    _logger.info('Dashboard menu given to %d user(s).', len(users))


def migrate(cr, version):
    if version:
        give_menu(api.Environment(cr, SUPERUSER_ID, {}))

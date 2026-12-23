"""The Point of Sale, Purchase and Attendances menus now open for their own
"Menu" group: give it to the users who saw the app before, so nobody loses it."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# new menu group -> the standard groups that opened the menu before
MENUS = {
    'bn_access_right.custom_pos_menu_group': ['point_of_sale.group_pos_user', 'point_of_sale.group_pos_manager'],
    'bn_access_right.custom_purchase_menu_group': ['purchase.group_purchase_user', 'purchase.group_purchase_manager'],
    'bn_access_right.custom_attendance_menu_group': ['hr_attendance.group_hr_attendance_officer'],
}


def give_menus(env):
    for menu_xmlid, standard in MENUS.items():
        menu_group = env.ref(menu_xmlid, raise_if_not_found=False)
        if not menu_group:
            continue
        users = env['res.users'].with_context(active_test=False)
        for xmlid in standard:
            group = env.ref(xmlid, raise_if_not_found=False)
            if group:
                users |= group.with_context(active_test=False).users
        users -= menu_group.with_context(active_test=False).users
        users = users.filtered(lambda u: not u.share)
        if users:
            menu_group.write({'users': [(4, user.id) for user in users]})
        _logger.info('%s given to %d user(s).', menu_group.full_name, len(users))


def migrate(cr, version):
    if version:
        give_menus(api.Environment(cr, SUPERUSER_ID, {}))

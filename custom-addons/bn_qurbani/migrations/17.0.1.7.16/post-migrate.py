import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """The Qurbani button of the POS Actions now needs the Qurbani POS Action
    group, like the other programs (every cashier had it): on this upgrade the
    Point of Sale users get the group, so nobody loses the button. Remove it
    from the cashiers who should not use it."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    group = env.ref('bn_qurbani.qurbani_pos_action_group', raise_if_not_found=False)
    pos_user = env.ref('point_of_sale.group_pos_user', raise_if_not_found=False)
    if not group or not pos_user:
        return
    users = pos_user.users.filtered(lambda user: user.active and not user.share) - group.users
    if users:
        group.users = [(4, user.id) for user in users]
    _logger.info("Qurbani POS Action given to the Point of Sale users: %s", users.mapped('login'))

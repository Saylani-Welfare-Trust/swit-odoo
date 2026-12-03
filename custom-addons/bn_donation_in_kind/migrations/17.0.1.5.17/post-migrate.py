import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """The Donation In Kind button of the POS Actions now needs the Donation In
    Kind POS Action group (it was shown to every cashier). The cashiers who
    already recorded donations in kind at the POS get the group, so their
    button stays."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    group = env.ref('bn_donation_in_kind.donation_in_kind_pos_action_group', raise_if_not_found=False)
    if not group:
        return
    cr.execute("""
        SELECT DISTINCT create_uid FROM donation_in_kind
         WHERE pos_session_id IS NOT NULL AND create_uid IS NOT NULL
    """)
    users = env['res.users'].browse([row[0] for row in cr.fetchall()]).exists() - group.users
    users = users.filtered(lambda user: user.active and not user.share)
    if users:
        group.users = [(4, user.id) for user in users]
    _logger.info("Donation In Kind POS Action given to the cashiers who used it: %s", users.mapped('login'))

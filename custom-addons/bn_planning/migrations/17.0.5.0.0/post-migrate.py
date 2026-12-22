import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Location plans have their own app (Location Plan), gated by its own Menu
    group: the users who make them (Planning User) get it, so they keep seeing
    their plans. The consolidated plans no longer have a Source Location: the
    goods leave from the warehouse holding them."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    users = env.ref('bn_planning.group_planning_user').with_context(active_test=False).users
    menu = env.ref('bn_planning.group_location_plan_root')
    missing = users - menu.users
    if missing:
        menu.write({'users': [(4, user.id) for user in missing]})
    _logger.info('Location Plan menu given to %d Planning user(s).', len(missing))

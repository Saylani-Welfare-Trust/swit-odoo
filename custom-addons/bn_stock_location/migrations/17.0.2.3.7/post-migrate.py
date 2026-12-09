import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.bn_stock_location.models.node_setup import NOT_NATIONAL_GROUP_XMLIDS

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """All Branches / Sites now follows the national roles. Mark the national
    users who have one; take it back from the users who got it only from an
    Audit Trail menu / user / manager / administrator role (wrongly counted as
    Audit), then give them their employee's branch."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    Users = env['res.users'].with_context(active_test=False)
    Setup = env['node.setup']
    nationals = Users.search([('share', '=', False), ('all_nodes', '=', True)])
    by_role = Setup._national_users(nationals)
    by_role.write({'all_nodes': True, 'all_nodes_by_role': True})
    trail = env['res.groups']
    for xmlid in NOT_NATIONAL_GROUP_XMLIDS:
        trail |= env.ref(xmlid, raise_if_not_found=False) or env['res.groups']
    wrong = (nationals - by_role).filtered(lambda u: u.groups_id & trail)
    if wrong:
        wrong.write({'all_nodes': False, 'all_nodes_by_role': False})
        Setup._fill_users()
        _logger.warning("All Branches / Sites removed from %s user(s) who had it only from an Audit Trail role: %s",
                        len(wrong), ', '.join('%s (%s)' % (u.name, u.login) for u in wrong))
    _logger.info("All Branches / Sites: %s user(s) by a national role, %s ticked by hand",
                 len(by_role), len(nationals - by_role - wrong))
    env['res.users']._scope_changed()

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Program documents take goods from the user's own Allowed Warehouses /
    Source Locations again (user settings, not the Branches / Sites).

    - Each internal user gets, once, the warehouses they use today (those of
      their Branches / Sites; all for a national user) as Allowed Warehouses, so
      nobody is blocked; no Source Location listed means all of each warehouse.
    - Each program document with a transfer shows where it left from.

    End of the update: every program module is loaded by then."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    users = env['res.users'].with_context(active_test=False).search([('share', '=', False)])
    filled = 0
    for user in users:
        if user.program_warehouse_ids or user._program_unrestricted():
            continue
        warehouses = user.scope_warehouse_ids
        if not warehouses:
            continue
        vals = {'program_warehouse_ids': [(6, 0, warehouses.ids)]}
        node = user._default_node()
        default = node.sudo()._node_warehouse(raise_if_none=False) if node else False
        if default and default in warehouses:
            vals['program_default_warehouse_id'] = default.id
        user.write(vals)
        filled += 1
    _logger.info('Allowed Warehouses of %s users filled from their Branches / Sites.', filled)

    pickings = env['stock.picking'].search([
        ('picking_type_id.program_type', '!=', False), ('state', '!=', 'cancel'),
        ('location_id.usage', '=', 'internal')], order='id')
    for picking in pickings:
        picking._bn_program_records()._bn_follow_picking(picking)
    _logger.info('Warehouse / Source Location of program documents set from %s transfers.', len(pickings))

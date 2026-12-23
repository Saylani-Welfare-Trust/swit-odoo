import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Each program document with a transfer shows the Warehouse / Source
    Location it left from (chosen among the warehouses of the user's Branches /
    Sites). End of the update: every program module is loaded by then."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    pickings = env['stock.picking'].search([
        ('picking_type_id.program_type', '!=', False), ('state', '!=', 'cancel'),
        ('location_id.usage', '=', 'internal')], order='id')
    for picking in pickings:
        picking._bn_program_records()._bn_follow_picking(picking)
    _logger.info('Warehouse / Source Location of program documents set from %s transfers.', len(pickings))

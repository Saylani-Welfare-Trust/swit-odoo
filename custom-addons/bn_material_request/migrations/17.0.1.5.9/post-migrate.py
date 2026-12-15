import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Purchase Requests saved from the form got each Material Request product
    twice: the form's line (its link to the Material Request line was not
    sent) and the line the server added for it. Remove the copy: an unlinked
    line of the same product and unit as a linked line of the same Purchase
    Request, with nothing of it sent out on an RFQ. If only the copy has gone
    out on an RFQ, it keeps the link and the other one goes."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    Line = env['purchase.requisition.line']
    linked = Line.search([('material_request_line_id', '!=', False), ('requisition_id.state', '!=', 'cancel')])
    removed = []
    for line in linked:
        if not line.exists():
            continue
        copies = line.requisition_id.line_ids.filtered(
            lambda l: not l.material_request_line_id and l.product_id == line.product_id
            and l.product_uom_id == line.product_uom_id)
        for copy in copies[:1]:
            if copy.locked_qty and not line.locked_qty:
                copy.material_request_line_id = line.material_request_line_id
                drop = line
            elif not copy.locked_qty:
                drop = copy
            else:
                continue
            removed.append('%s %s %s' % (drop.requisition_id.name, drop.product_id.display_name, drop.product_qty))
            drop.unlink()
    _logger.info('Duplicate Material Request lines removed from Purchase Requests: %s', ', '.join(removed) or 'none')

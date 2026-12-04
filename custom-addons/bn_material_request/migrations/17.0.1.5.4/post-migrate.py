import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Purchase Requests kept on their RFQs the quantity sent out, even after
    the RFQs were lowered (10 sent out, 1 left on each RFQ): what they keep now
    follows the RFQs, and the rest is left to order again."""
    cr.execute("UPDATE purchase_requisition_line_lock SET requested_qty = quantity WHERE requested_qty IS NULL")
    env = api.Environment(cr, SUPERUSER_ID, {})
    Lock = env['purchase.requisition.line.lock']
    locks = Lock.search([('released', '=', False)])
    before = {lock.id: lock.quantity for lock in locks}
    locks.order_ids._sync_requisition_locks()
    changed = locks.filtered(lambda lock: lock.quantity != before[lock.id])
    _logger.info('Purchase Request quantities on RFQs brought in line with the RFQs: %s',
                 ', '.join('%s %s: %s -> %s' % (lock.requisition_id.name, lock.requisition_line_id.product_id.display_name,
                                                before[lock.id], lock.quantity) for lock in changed) or 'none')

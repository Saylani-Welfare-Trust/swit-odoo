import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Number the paid orders left without a receipt number (DN # ...-0000)."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    orders = env['pos.order']._fill_missing_pos_order_seq()
    _logger.info('Receipt numbers given to %s paid orders that had none: %s',
                 len(orders), ', '.join(orders.mapped('name')))

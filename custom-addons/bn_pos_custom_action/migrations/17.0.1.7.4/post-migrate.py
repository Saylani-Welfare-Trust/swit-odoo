import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Paid orders still without a receipt number (Source Document / DN #
    ending in 0000) are numbered, oldest first, and their DN # corrected, also
    one made with another branch code or counter than the shop has today."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    Order = env['pos.order']
    numbered = Order._fill_missing_pos_order_seq()
    repaired = Order._repair_dn_placeholders()
    _logger.info('Receipt numbers given to %s paid orders; DN # ending in 0000 corrected on %s orders',
                 len(numbered), len(repaired))

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Orders saved before they were paid kept a DN # ending in 0000 (Source
    Document, DN Number, livestock records, rider collections) after they got
    their receipt number: it is replaced by the order's DN #. Run by each module
    that stores a copy, as the copies load with their module."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    orders = env['pos.order']._repair_dn_placeholders()
    _logger.info('DN # ending in 0000 replaced on %s POS orders: %s',
                 len(orders), ', '.join(orders.mapped('name')))

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Cheques given back ("Settle Order") in the still open session that took
    them, paid back in cash: the return now gives the cheque back by its own
    method, so the closing makes no deposit line for it."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    returns = env['pos.order'].search([
        ('pos_cheque_order_id', '!=', 0), ('session_id.state', '!=', 'closed'),
        ('state', 'in', ('paid', 'done', 'invoiced'))])
    for ret in returns:
        order = env['pos.order'].browse(ret.pos_cheque_order_id).exists()
        if order and order.pos_cheque_id.state == 'cancel' and ret._bn_return_cheque_in_its_session(order):
            _logger.info("POS cheque %s: return %s now gives it back by the cheque", order.pos_cheque_id.name, ret.name)

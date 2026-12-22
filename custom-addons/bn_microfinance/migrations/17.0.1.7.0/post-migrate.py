"""17.0.1.7.0: Microfinance delivers without a sale order.

The sale orders made for loans before (never invoiced: nothing was sold)
stay as history, locked and with Nothing to Invoice, so they leave the
"To Invoice" lists. Deliveries still open go on as they are."""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        UPDATE sale_order so
           SET invoice_status = 'no', locked = TRUE
          FROM microfinance mf
         WHERE mf.sale_order_id = so.id
           AND so.id NOT IN (SELECT order_id FROM sale_order_line l
                               JOIN sale_order_line_invoice_rel r ON r.order_line_id = l.id)
     RETURNING so.id""")
    orders = [row[0] for row in cr.fetchall()]
    if orders:
        cr.execute("UPDATE sale_order_line SET invoice_status = 'no', qty_to_invoice = 0 WHERE order_id IN %s",
                   [tuple(orders)])
    _logger.info('Microfinance: %s sale orders of loans set to Nothing to Invoice.', len(orders))

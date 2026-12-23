import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Schemes whose applications already have several products or a quantity
    other than 1 get "Multiple Products & Quantity" ticked, so nothing in use
    breaks; every other scheme stays one product, quantity 1."""
    cr.execute("""
        UPDATE microfinance_scheme s SET multi_product = TRUE
         WHERE s.id IN (SELECT m.microfinance_scheme_id
                          FROM microfinance m JOIN microfinance_product_line l ON l.microfinance_id = m.id
                         WHERE m.microfinance_scheme_id IS NOT NULL
                         GROUP BY m.id, m.microfinance_scheme_id
                        HAVING count(*) > 1 OR bool_or(l.quantity <> 1))""")
    _logger.info('"Multiple Products & Quantity" ticked on %s schemes already using it.', cr.rowcount)

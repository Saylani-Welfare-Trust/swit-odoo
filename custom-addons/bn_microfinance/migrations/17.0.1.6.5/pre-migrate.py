import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Scheme name, scheme line name and the setup's product become required;
    a product is set up once per scheme line."""
    cr.execute("UPDATE microfinance_scheme SET name = 'Scheme ' || id WHERE name IS NULL OR name = ''")
    cr.execute("UPDATE microfinance_scheme_line SET name = 'Application ' || id WHERE name IS NULL OR name = ''")
    # setups without a product cannot be on an application: removed
    cr.execute("""DELETE FROM loan_product_line s WHERE s.product_id IS NULL
                  AND NOT EXISTS (SELECT 1 FROM microfinance_product_line l WHERE l.loan_product_line_id = s.id)""")
    if cr.rowcount:
        _logger.info('Microfinance: %s scheme product setup(s) without a product removed', cr.rowcount)
    cr.execute("""SELECT microfinance_scheme_line_id, product_id, array_agg(id ORDER BY id)
                    FROM loan_product_line WHERE product_id IS NOT NULL
                   GROUP BY 1, 2 HAVING count(*) > 1""")
    for line_id, product_id, ids in cr.fetchall():
        _logger.warning('Microfinance scheme line %s sets up product %s several times (setups %s): '
                        'keep one and delete the others in Master Setup > Microfinance Scheme.', line_id, product_id, ids)

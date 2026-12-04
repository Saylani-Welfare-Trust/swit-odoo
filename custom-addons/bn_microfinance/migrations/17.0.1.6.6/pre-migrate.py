import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Combos are removed: an application keeps the products it was given (its
    product lines); only the link to the combo they were filled from goes.
    The combo tables, fields, views and access rights are removed by the upgrade."""
    cr.execute("SELECT to_regclass('microfinance_combo')")
    if cr.fetchone()[0]:
        cr.execute("SELECT count(*) FROM microfinance_combo")
        _logger.info('Microfinance: %s combo(s) removed; applications keep their product lines', cr.fetchone()[0])
    for table in ('microfinance', 'microfinance_product_line'):
        cr.execute("ALTER TABLE %s DROP COLUMN IF EXISTS combo_id" % table)

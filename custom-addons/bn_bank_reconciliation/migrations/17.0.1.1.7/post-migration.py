import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Net Amount is money in positive (Credit - Debit), as the Closing Balance:
    recompute the stored amounts and the reconciliations' Total Amount."""
    if not version:
        return
    for table in ('bank_reconciliation_transaction', 'bank_reconciliation_reconciled'):
        cr.execute("UPDATE %s SET amount = COALESCE(credit, 0) - COALESCE(debit, 0)" % table)
        _logger.info('Net Amount recomputed on %s rows of %s', cr.rowcount, table)
    cr.execute("""
        UPDATE bank_reconciliation_master m
           SET total_amount = COALESCE(t.total, 0)
          FROM (SELECT master_id, SUM(COALESCE(credit, 0) - COALESCE(debit, 0)) AS total
                  FROM bank_reconciliation_transaction GROUP BY master_id) t
         WHERE t.master_id = m.id
    """)

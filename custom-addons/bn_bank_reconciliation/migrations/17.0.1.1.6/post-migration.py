import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Closing Balance is stored and was opening + debit - credit. On a statement
    Credit is money in: set it to opening - debit + credit on the existing
    reconciliations. Idempotent."""
    if not version:
        return
    cr.execute("""
        UPDATE bank_reconciliation_master
           SET closing_balance = COALESCE(opening_balance, 0) - COALESCE(total_debit, 0) + COALESCE(total_credit, 0)
    """)
    _logger.info('Closing Balance recomputed on %s bank reconciliations', cr.rowcount)

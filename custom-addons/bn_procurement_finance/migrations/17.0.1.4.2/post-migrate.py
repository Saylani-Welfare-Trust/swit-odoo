# -*- coding: utf-8 -*-
"""Draft vendor bills still marked as Finance confirmed (reset to draft
before a reset withdrew the confirmation) had no button to post them:
Finance confirms them again (Finance Confirm & Post)."""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        UPDATE account_move
           SET finance_confirmed = FALSE, finance_confirmed_by = NULL, finance_confirmed_date = NULL,
               forwarded_to_treasury = FALSE, treasury_forwarded_by = NULL, treasury_forwarded_date = NULL
         WHERE move_type = 'in_invoice' AND state = 'draft'
           AND (finance_confirmed IS TRUE OR forwarded_to_treasury IS TRUE)
    """)
    _logger.info("Draft vendor bills to be confirmed by Finance again: %s", cr.rowcount)
    cr.execute("""
        SELECT m.name
          FROM account_move m
         WHERE m.move_type = 'in_invoice' AND m.state = 'posted' AND m.finance_confirmed IS NOT TRUE
           AND m.payment_state NOT IN ('paid', 'in_payment', 'reversed')
           AND EXISTS (SELECT 1 FROM account_move_line l WHERE l.move_id = m.id AND l.purchase_line_id IS NOT NULL)
         ORDER BY m.name
    """)
    names = [r[0] for r in cr.fetchall()]
    if names:
        _logger.warning("Posted Purchase Order bills not confirmed by Finance (Finance Confirm before payment): %s",
                        ', '.join(names))

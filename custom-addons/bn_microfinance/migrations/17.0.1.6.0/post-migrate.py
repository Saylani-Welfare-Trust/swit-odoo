import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Each application gets one product line: its product x 1, with the
    advance donation it had. Its amounts (price, Security Deposit, installment,
    contribution) are the same as before."""
    cr.execute("SELECT to_regclass('bn_mf_product_premig')")
    if not cr.fetchone()[0]:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'tracking_disable': True, 'mail_notrack': True}, su=True)
    cr.execute("""SELECT p.id, p.product_id, p.advance_donation_id, p.advance_donation_amount
                    FROM bn_mf_product_premig p
                    JOIN microfinance m ON m.id = p.id
                   WHERE NOT EXISTS (SELECT 1 FROM microfinance_product_line l WHERE l.microfinance_id = p.id)""")
    rows = cr.fetchall()
    Line = env['microfinance.product.line']
    vals = [{'microfinance_id': mf_id, 'product_id': product_id, 'quantity': 1.0,
             'advance_donation_id': donation_id or False, 'advance_donation_amount': amount or 0.0}
            for mf_id, product_id, donation_id, amount in rows]
    if vals:
        Line.with_context(mf_migration=True).create(vals)
    applications = env['microfinance'].with_context(active_test=False).search([])
    for name in ('product_id', 'product_amount', 'security_deposit', 'amount', 'advance_donation_id',
                 'advance_donation_amount', 'total_amount', 'installment_amount', 'installment_period'):
        if name in applications._fields and applications._fields[name].compute:
            env.add_to_compute(applications._fields[name], applications)
    applications.flush_recordset()
    cr.execute("DROP TABLE bn_mf_product_premig")
    _logger.info("Microfinance: %s application(s) got their product as a product line.", len(vals))

"""Planning 2.0, last step: the old report view and the seven old line tables
(with their requisition links) are dropped, their lines having been copied
into the plan lines by post-migrate. Odoo removes the old models' records but
leaves tables of models no longer in the code."""
import logging

from odoo.tools.sql import table_exists

_logger = logging.getLogger(__name__)

TABS = ('kitchen', 'madaris', 'medical', 'livestock', 'food', 'ration', 'meat')


def migrate(cr, version):
    if not version:
        return
    cr.execute('DROP VIEW IF EXISTS report_monthly_planning_line CASCADE')
    dropped = []
    for tab in TABS:
        for table in ('monthly_planning_%s_purchase_requisition_rel' % tab, 'monthly_planning_%s' % tab):
            if table_exists(cr, table):
                cr.execute('DROP TABLE "%s" CASCADE' % table)
                dropped.append(table)
    _logger.info('Planning: old tables dropped: %s', ', '.join(dropped) or 'none')

"""Planning 2.0 (from 1.x): the Kitchen, Madaris, Medical, Livestock, Food,
Ration and Meat lines of every old plan become its product lines (Requested
Qty per product), to read: these plans are kept as old plans. The old tables
go in end-migrate."""
import logging
from collections import defaultdict

from odoo import SUPERUSER_ID, api
from odoo.tools.sql import table_exists

_logger = logging.getLogger(__name__)

TABS = ('kitchen', 'madaris', 'medical', 'livestock', 'food', 'ration', 'meat')


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'planning_migration': True, 'planning_sync': True,
                                             'tracking_disable': True})
    totals = defaultdict(float)
    for tab in TABS:
        table = 'monthly_planning_%s' % tab
        if not table_exists(cr, table):
            continue
        cr.execute("""
            SELECT l.monthly_planning_id, l.product_id, SUM(GREATEST(COALESCE(l.quantity, 0), 0))
              FROM %s l JOIN monthly_planning p ON p.id = l.monthly_planning_id
             WHERE l.product_id IS NOT NULL
             GROUP BY l.monthly_planning_id, l.product_id
        """ % table)
        for plan_id, product_id, quantity in cr.fetchall():
            totals[(plan_id, product_id)] += quantity
    cr.execute("SELECT plan_id, product_id FROM monthly_planning_product")
    existing = set(cr.fetchall())
    env['monthly.planning.product'].create([
        {'plan_id': plan_id, 'product_id': product_id, 'requested_qty': quantity, 'requested_edited': True}
        for (plan_id, product_id), quantity in totals.items() if (plan_id, product_id) not in existing])
    _logger.info('Planning: %s product line(s) copied from the old tabs.', len(totals))

"""Planning 3.0, after the update: the manual goods lines of the plans that keep
working become their product lines (Requested Qty, as typed); the internal
transfer job goes. (The program lines themselves are gone since 4.0: their
table is read directly, before Odoo drops it.)"""
import logging

from odoo import SUPERUSER_ID, api
from odoo.tools.sql import column_exists, table_exists

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'planning_migration': True, 'planning_sync': True,
                                             'tracking_disable': True})
    cron = env.ref('bn_planning.ir_cron_monthly_planning_internal_transfer', raise_if_not_found=False)
    if cron:
        cron.unlink()
    if not table_exists(cr, 'planning_line') or not all(
            column_exists(cr, 'planning_line', c) for c in ('is_auto', 'kind', 'plan_id', 'product_id')):
        return
    cr.execute("""
        SELECT l.plan_id, l.product_id, SUM(GREATEST(COALESCE(l.quantity, 0), 0))
          FROM planning_line l
          JOIN monthly_planning p ON p.id = l.plan_id
         WHERE NOT COALESCE(l.is_auto, false) AND l.kind = 'goods' AND l.product_id IS NOT NULL
           AND NOT COALESCE(p.legacy, false) AND p.plan_kind = 'location'
         GROUP BY l.plan_id, l.product_id
    """)
    rows = cr.fetchall()
    cr.execute("SELECT plan_id, product_id FROM monthly_planning_product")
    existing = set(cr.fetchall())
    env['monthly.planning.product'].create([
        {'plan_id': plan_id, 'product_id': product_id, 'requested_qty': quantity, 'requested_edited': True}
        for plan_id, product_id, quantity in rows if (plan_id, product_id) not in existing])
    _logger.info('Planning 3.0: %s typed product line(s) kept on the plans.', len(rows))

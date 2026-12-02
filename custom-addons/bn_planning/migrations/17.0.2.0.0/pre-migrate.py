"""Planning 2.0: a Monthly Planning becomes a plan (daily, weekly or monthly).

Before the new fields are created: the period from the span of the plan (1 day
daily, 7 days weekly, else monthly with its own dates kept), Active becomes
Approved, plans already ended become Closed, and the warehouse comes from the
plan's locations."""
import logging

from odoo.tools.sql import column_exists, create_column

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    # the views are all rewritten: the old ones (several inherit the plan's
    # views with the old tabs' fields) go, the new ones are loaded after this
    cr.execute("""
        DELETE FROM ir_ui_view WHERE id IN (
            SELECT res_id FROM ir_model_data WHERE module = 'bn_planning' AND model = 'ir.ui.view')
    """)
    cr.execute("DELETE FROM ir_model_data WHERE module = 'bn_planning' AND model = 'ir.ui.view'")
    if not column_exists(cr, 'monthly_planning', 'period'):
        create_column(cr, 'monthly_planning', 'period', 'varchar')
    cr.execute("""
        UPDATE monthly_planning SET period = CASE
            WHEN to_date - from_date = 0 THEN 'daily'
            WHEN to_date - from_date = 6 THEN 'weekly'
            ELSE 'monthly' END
         WHERE period IS NULL
    """)
    cr.execute("UPDATE monthly_planning SET state = 'approved' WHERE state = 'active'")
    if not column_exists(cr, 'monthly_planning', 'closed_on'):
        create_column(cr, 'monthly_planning', 'closed_on', 'date')
    cr.execute("""
        UPDATE monthly_planning SET state = 'closed', closed_on = CURRENT_DATE
         WHERE to_date < CURRENT_DATE AND state != 'closed'
    """)
    _logger.info('Planning: %s plan(s) closed (ended before the upgrade).', cr.rowcount)
    if not column_exists(cr, 'monthly_planning', 'warehouse_id'):
        create_column(cr, 'monthly_planning', 'warehouse_id', 'int4')
    cr.execute("""
        UPDATE monthly_planning mp
           SET warehouse_id = COALESCE(src.warehouse_id, dest.warehouse_id)
          FROM monthly_planning p
          LEFT JOIN stock_location src ON src.id = p.source_location_id
          LEFT JOIN stock_location dest ON dest.id = p.location_dest_id
         WHERE mp.id = p.id AND mp.warehouse_id IS NULL
    """)
    cr.execute("""
        UPDATE monthly_planning
           SET warehouse_id = (SELECT id FROM stock_warehouse WHERE active ORDER BY id LIMIT 1)
         WHERE warehouse_id IS NULL
    """)
    if cr.rowcount:
        _logger.warning('Planning: %s plan(s) had no location in a warehouse: the first warehouse is set.',
                        cr.rowcount)

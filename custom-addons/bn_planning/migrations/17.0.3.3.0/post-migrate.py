import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Plans are made per location (their Branch / Site is the location's):
    the schedules list locations, the stock location of each warehouse they
    listed. Existing plans keep their Branch / Site, warehouse and location."""
    cr.execute("SELECT to_regclass('planning_schedule_warehouse_rel')")
    if not cr.fetchone()[0]:
        return
    cr.execute("""
        INSERT INTO planning_schedule_location_rel (schedule_id, location_id)
        SELECT DISTINCT rel.schedule_id, wh.lot_stock_id
          FROM planning_schedule_warehouse_rel rel
          JOIN stock_warehouse wh ON wh.id = rel.warehouse_id
         WHERE wh.lot_stock_id IS NOT NULL
        ON CONFLICT DO NOTHING
    """)
    _logger.info('Planning: %s location(s) set on the plan schedules from their warehouses.', cr.rowcount)
    cr.execute('DROP TABLE planning_schedule_warehouse_rel')

"""Planning 3.0: location plans and consolidated plans.

Before the new fields are created: the Finance step goes (Finance Approval
becomes Approved); every plan becomes a location plan; a plan still in Draft or
Submitted with a single program keeps working (back to Draft, with its program),
every other plan is kept as an old plan, to read."""
import logging

from odoo.tools.sql import column_exists, create_column, table_exists

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("UPDATE monthly_planning SET state = 'approved' WHERE state = 'finance'")
    if column_exists(cr, 'monthly_planning', 'plan_kind'):
        return  # already done
    for column, kind in (('plan_kind', 'varchar'), ('legacy', 'boolean'), ('program_id', 'int4')):
        if not column_exists(cr, 'monthly_planning', column):
            create_column(cr, 'monthly_planning', column, kind)
    cr.execute("UPDATE monthly_planning SET plan_kind = 'location' WHERE plan_kind IS NULL")
    if table_exists(cr, 'monthly_planning_program_rel'):
        cr.execute("""
        UPDATE monthly_planning p SET program_id = r.program_id
          FROM (SELECT plan_id, MIN(program_id) AS program_id FROM monthly_planning_program_rel
                 GROUP BY plan_id HAVING COUNT(*) = 1) r
         WHERE r.plan_id = p.id AND p.state IN ('draft', 'submitted') AND p.program_id IS NULL
    """)
    cr.execute("UPDATE monthly_planning SET legacy = (program_id IS NULL)")
    cr.execute("UPDATE monthly_planning SET state = 'draft' WHERE state = 'submitted' AND NOT legacy")
    cr.execute("SELECT COUNT(*) FILTER (WHERE legacy), COUNT(*) FILTER (WHERE NOT legacy) FROM monthly_planning")
    old, kept = cr.fetchone()
    _logger.info('Planning 3.0: %s old plan(s) kept to read, %s plan(s) now location plans in Draft.', old, kept)

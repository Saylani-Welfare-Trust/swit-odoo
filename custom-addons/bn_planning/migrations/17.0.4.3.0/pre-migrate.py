"""Planning 4.3, before the module loads.

A database that ran the first Planning 4.0 lost its programs table (dropped
with its foreign keys) while its plans kept the old program ids. Those ids
point at no program, or at a program made again later with the same id: they
are cleared here (kept aside to be matched again by name after the update), so
the foreign key can be made again."""
import logging

_logger = logging.getLogger(__name__)


def _exists(cr, table, column=None):
    if column:
        cr.execute("SELECT 1 FROM information_schema.columns WHERE table_name = %s AND column_name = %s",
                   (table, column))
    else:
        cr.execute("SELECT 1 FROM information_schema.tables WHERE table_name = %s", (table,))
    return bool(cr.fetchone())


def migrate(cr, version):
    if not version or not _exists(cr, 'monthly_planning', 'program_id'):
        return
    if _exists(cr, 'planning_program'):
        cr.execute("""
            UPDATE monthly_planning plan SET program_id = NULL
             WHERE program_id IS NOT NULL
               AND NOT EXISTS (SELECT 1 FROM planning_program p WHERE p.id = plan.program_id)""")
    else:
        cr.execute("UPDATE monthly_planning SET program_id = NULL WHERE program_id IS NOT NULL")
    if cr.rowcount:
        _logger.info('Planning 4.3: %s plan(s) pointed at a program that no longer exists: cleared, to be '
                     'matched again by name.', cr.rowcount)

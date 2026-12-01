import logging

from odoo.tools import sql

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Master Setup > Livestock Locations is gone: a warehouse's livestock lands in
    its location marked Is Livestock Location. The locations chosen there are
    marked, so the animals keep landing where they did."""
    if not sql.table_exists(cr, 'livestock_source_location'):
        return
    cr.execute("""
        UPDATE stock_location SET is_livestock_location = TRUE
         WHERE id IN (SELECT location_id FROM livestock_source_location WHERE location_id IS NOT NULL)
    """)
    _logger.info('Locations marked Is Livestock Location (from Master Setup > Livestock Locations): %s', cr.rowcount)

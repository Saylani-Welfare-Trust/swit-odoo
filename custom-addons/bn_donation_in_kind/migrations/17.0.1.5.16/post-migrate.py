import logging

from odoo.tools import sql

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """The Donation In Kind Config no longer holds a location: each warehouse's
    location marked Is Donation In Kind Location is used. The location set
    there is marked, so it stays the default where it was; its old columns go."""
    if sql.column_exists(cr, 'donation_in_kind_config', 'location_id'):
        cr.execute("""
            UPDATE stock_location SET is_donation_in_kind_location = TRUE
             WHERE id IN (SELECT location_id FROM donation_in_kind_config WHERE location_id IS NOT NULL)
        """)
        _logger.info('Locations marked Is Donation In Kind Location (from the Donation In Kind Config): %s', cr.rowcount)
    for column in ('location_id', 'picking_type_id'):
        if sql.column_exists(cr, 'donation_in_kind_config', column):
            cr.execute('ALTER TABLE donation_in_kind_config DROP COLUMN "%s"' % column)

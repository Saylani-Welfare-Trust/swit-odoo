import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """The user's own Allowed Warehouses / Source Locations and defaults are
    gone from res.users (the choices come from the Branches / Sites again):
    drop what they stored."""
    cr.execute('DROP TABLE IF EXISTS res_users_program_warehouse_rel')
    cr.execute('DROP TABLE IF EXISTS res_users_program_location_rel')
    cr.execute('ALTER TABLE res_users DROP COLUMN IF EXISTS program_default_warehouse_id, '
               'DROP COLUMN IF EXISTS program_default_location_id')
    _logger.info('Program warehouse / location lists removed from users.')

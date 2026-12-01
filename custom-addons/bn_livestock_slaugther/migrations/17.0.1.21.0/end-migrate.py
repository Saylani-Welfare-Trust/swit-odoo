from odoo.tools import sql


def migrate(cr, version):
    """After the upgrade: the table of Master Setup > Livestock Locations (read by
    post-migrate) is dropped."""
    if sql.table_exists(cr, 'livestock_source_location'):
        cr.execute('DROP TABLE livestock_source_location CASCADE')

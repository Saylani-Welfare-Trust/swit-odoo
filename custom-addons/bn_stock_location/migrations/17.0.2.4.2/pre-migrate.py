import logging

_logger = logging.getLogger(__name__)

# the user form shows display-only copies of the scope fields (records of the
# companies switched on); views of other modules placed after the old ones
RENAMED = {
    'node_scope_ids': 'scope_node_display_ids',
    'scope_warehouse_ids': 'scope_warehouse_display_ids',
    'scope_location_ids': 'scope_location_display_ids',
    'node_picking_type_ids': 'scope_picking_type_display_ids',
}


def migrate(cr, version):
    """Saved user-form views that hook on the old scope fields (e.g. Donation
    Box Cities) follow the new ones, so the update does not fail before their
    own module is updated."""
    changed = 0
    for old, new in RENAMED.items():
        cr.execute("""
            UPDATE ir_ui_view
               SET arch_db = replace(arch_db::text, %s, %s)::jsonb
             WHERE model = 'res.users' AND inherit_id IS NOT NULL
               AND arch_db::text LIKE %s""",
                   ["@name='%s'" % old, "@name='%s'" % new, "%%xpath%%@name='%s'%%" % old])
        changed += cr.rowcount
    _logger.info('User form views following the display scope fields: %s.', changed)

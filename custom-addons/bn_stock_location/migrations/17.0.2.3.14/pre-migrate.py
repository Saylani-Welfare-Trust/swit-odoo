import logging

_logger = logging.getLogger(__name__)

PROGRAM_MODULES = ('bn_welfare', 'bn_sadqa_e_jariya', 'bn_direct_deposit', 'bn_donation_home_service',
                   'bn_medical_equipment')
REMOVED = r'(allowed_source_location_ids|source_location_id|allowed_destination_location_ids|' \
          r'destination_location_id|allowed_warehouse_ids|name="warehouse_id")'


def migrate(cr, version):
    """The program documents no longer choose a Source / Destination Location
    (nor Medical Equipment a Ship From warehouse): the storekeeper chooses the
    source on the transfer. Their inherited views still in the database show
    the removed fields, and the parent forms reloaded first would fail with
    them: drop them, their modules (upgraded with this one) load them again."""
    cr.execute("""
        SELECT v.id, d.module || '.' || d.name
          FROM ir_ui_view v
          JOIN ir_model_data d ON d.model = 'ir.ui.view' AND d.res_id = v.id
         WHERE v.inherit_id IS NOT NULL AND d.module IN %s AND v.arch_db::text ~ %s
    """, (PROGRAM_MODULES, REMOVED))
    rows = cr.fetchall()
    if not rows:
        return
    ids = tuple(row[0] for row in rows)
    # views inheriting them (dropped with them by the cascade) are loaded again too
    cr.execute("""
        WITH RECURSIVE tree(id) AS (
            SELECT id FROM ir_ui_view WHERE id IN %s
            UNION SELECT v.id FROM ir_ui_view v JOIN tree t ON v.inherit_id = t.id)
        DELETE FROM ir_model_data WHERE model = 'ir.ui.view' AND res_id IN (SELECT id FROM tree)
    """, (ids,))
    cr.execute("DELETE FROM ir_ui_view WHERE id IN %s", (ids,))
    _logger.info('Program views with the removed location fields dropped (loaded again): %s',
                 ', '.join(row[1] for row in rows))

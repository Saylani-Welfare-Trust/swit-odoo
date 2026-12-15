# -*- coding: utf-8 -*-
"""Before this version, an administrator's changes to menus, record rules,
access rights and groups were not recorded, so this upgrade itself would
reset them. Runs before any module data of this upgrade is loaded and keeps
the changes it can find.

A record changed by a module upgrade has the time of that upgrade: the
module's views and actions are written in the same transaction. (The module
rows themselves are no reference: starting an upgrade rewrites them.) A
record whose last change is not within two minutes of any module data load
was changed on screen (or by a script) and is kept.
"""
import logging

_logger = logging.getLogger(__name__)

MODELS = {
    'ir.ui.menu': 'ir_ui_menu',
    'ir.rule': 'ir_rule',
    'ir.model.access': 'ir_model_access',
    'res.groups': 'res_groups',
}
# Groups the Settings page writes to (feature switches): not an
# administrator's change of the group itself.
SETTINGS_GROUPS = ('group_user', 'group_portal', 'group_public')
WINDOW = '2 minutes'
LOADED = ('ir_ui_view', 'ir_act_window', 'ir_act_server', 'ir_act_report_xml')


def migrate(cr, version):
    if not version:
        return
    cr.execute("ALTER TABLE ir_model_data ADD COLUMN IF NOT EXISTS bn_kept boolean")
    cr.execute("ALTER TABLE ir_model_data ADD COLUMN IF NOT EXISTS bn_kept_noupdate_was boolean")
    cr.execute("CREATE TEMP TABLE bn_load_times (t timestamp) ON COMMIT DROP")
    for table in LOADED:
        cr.execute(f"INSERT INTO bn_load_times SELECT DISTINCT write_date FROM {table} WHERE write_date IS NOT NULL")
    cr.execute("CREATE INDEX ON bn_load_times (t)")
    total = 0
    for model, table in MODELS.items():
        # Records upgrades would update (noupdate false); for groups also the
        # noupdate ones, which bn upgrade steps write directly.
        noupdate_cond = "" if model == 'res.groups' else "AND COALESCE(d.noupdate, false) = false"
        cr.execute(f"""
            WITH changed AS (
                SELECT DISTINCT r.id
                  FROM {table} r
                  JOIN ir_model_data d ON d.model = %s AND d.res_id = r.id
                 WHERE r.write_date IS NOT NULL
                   AND COALESCE(d.bn_kept, false) = false
                   {noupdate_cond}
                   AND NOT (d.module = 'base' AND d.name IN %s)
                   AND NOT EXISTS (
                        SELECT 1 FROM bn_load_times l
                         WHERE l.t BETWEEN r.write_date - interval '{WINDOW}'
                                       AND r.write_date + interval '{WINDOW}')
            )
            UPDATE ir_model_data d
               SET bn_kept_noupdate_was = COALESCE(d.noupdate, false), noupdate = true, bn_kept = true
              FROM changed
             WHERE d.model = %s AND d.res_id = changed.id
         RETURNING d.module || '.' || d.name
        """, (model, SETTINGS_GROUPS, model))
        names = [row[0] for row in cr.fetchall()]
        total += len(names)
        if names:
            _logger.info('Kept as set by an administrator (%s): %s', model, ', '.join(sorted(names)))
    _logger.info('Administrator changes kept: %d record(s)', total)

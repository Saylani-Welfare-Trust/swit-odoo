"""Planning 4.3.

- The lines the plan filled from Avg. Used are marked so (the form previews
  them again when the program, location, period or start date changes).
- Plans whose program does not match the program recorded in their history
  (or, without history, the one in their name) get it back: a database that
  ran the first Planning 4.0 made its programs again, maybe under other ids.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def _tracked_programs(env):
    """{plan id: the program name its history last recorded}."""
    field = env['ir.model.fields']._get('monthly.planning', 'program_id')
    env.cr.execute("""
        SELECT DISTINCT ON (m.res_id) m.res_id, v.new_value_char
          FROM mail_tracking_value v
          JOIN mail_message m ON m.id = v.mail_message_id
         WHERE m.model = 'monthly.planning'
           AND (v.field_id = %s OR (v.field_id IS NULL AND v.field_info->>'name' = 'program_id'))
         ORDER BY m.res_id, m.id DESC, v.id DESC""", (field.id or 0,))
    return {res_id: (name or '').strip() for res_id, name in env.cr.fetchall()}


def _program_in_name(programs, name):
    name = (name or '').lower()
    return next((p for p in programs.sorted(lambda p: -len(p.name or '')) if p.name and p.name.lower() in name),
                False)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE monthly_planning_product line SET from_trend = TRUE
          FROM monthly_planning plan
         WHERE plan.id = line.plan_id AND plan.plan_kind = 'location'
           AND COALESCE(line.requested_edited, FALSE) = FALSE
           AND (COALESCE(line.used_qty, 0) > 0 OR COALESCE(line.suggested_qty, 0) > 0)""")
    marked = cr.rowcount
    env = api.Environment(cr, SUPERUSER_ID, {'planning_sync': True, 'planning_migration': True,
                                             'tracking_disable': True})
    programs = env['planning.program'].with_context(active_test=False).search([])
    by_name = {p.name.strip().lower(): p for p in programs if p.name}
    tracked = _tracked_programs(env)
    fixed = 0
    plans = env['monthly.planning'].search([('legacy', '=', False)], order='plan_kind desc, id')  # location first
    for plan in plans:
        if plan.plan_kind == 'consolidated':
            found = plan.location_plan_ids.program_id
            wanted = found if len(found) == 1 else False
        else:
            wanted = False
        if not wanted and tracked.get(plan.id):
            wanted = by_name.get(tracked[plan.id].lower(), False)
        if not wanted:
            wanted = _program_in_name(programs, plan.name)
        if not wanted or wanted == plan.program_id:
            continue
        current = plan.program_id
        if current and plan.plan_kind == 'location' and plan.id not in tracked \
                and current.name and current.name.lower() in (plan.name or '').lower():
            continue  # its name agrees with its program
        try:
            with cr.savepoint():
                plan.write({'program_id': wanted.id})
        except Exception as error:  # noqa: BLE001 - one plan must not stop the update
            _logger.warning('Planning 4.3: %s kept its program %s (%s).', plan.display_name, current.name, error)
            continue
        plan.message_post(body='Planning 4.3: program set to %s (was %s), as recorded in its history or name.'
                          % (wanted.name, current.name or '-'))
        fixed += 1
    _logger.info('Planning 4.3: %s line(s) marked as filled from Avg. Used; %s plan(s) given back their program.',
                 marked, fixed)

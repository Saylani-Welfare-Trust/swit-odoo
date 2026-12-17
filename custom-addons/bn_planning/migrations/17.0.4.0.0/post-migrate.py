"""Planning 4.0, after the update.

- The Central Store of the Settings: the source of the latest consolidated plan.
- One consolidated plan per period and start date: those still before the HOD
  are merged; when one is already approved by the HOD, the others are kept as
  old plans (finished as before).
- One plan per location for any day: overlapping Draft location plans (one per
  program before) are merged into the first, the quantities typed added up.
- Draft location plans are filled again from what their location used (the
  quantities typed are kept).
- Followers, messages and activities of the removed models go."""
import logging
from collections import defaultdict

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

OPEN_STEPS = ('submitted', 'manager')
GONE = ('planning.program', 'planning.type', 'planning.line')


def _central_store(env):
    latest = env['monthly.planning'].search([('plan_kind', '=', 'consolidated'),
                                             ('source_location_id', '!=', False)], order='id desc', limit=1)
    for company in env['res.company'].search([('planning_source_location_id', '=', False)]):
        if latest and (not latest.source_location_id.company_id or latest.source_location_id.company_id == company):
            company.planning_source_location_id = latest.source_location_id


def _consolidated(env):
    Plan = env['monthly.planning']
    groups = defaultdict(lambda: Plan)
    for plan in Plan.search([('plan_kind', '=', 'consolidated'), ('legacy', '=', False)], order='id'):
        groups[(plan.period, plan.from_date)] |= plan
    merged = kept_old = 0
    for plans in groups.values():
        if len(plans) < 2:
            continue
        later = plans.filtered(lambda p: p.state not in OPEN_STEPS)
        if later:
            keep = later[0]
            old = plans - keep
            old.write({'legacy': True})
            for plan in old:
                plan.message_post(body='Planning 4.0: one consolidated plan per period and start date is kept '
                                       '(%s); this one is kept as an old plan, to finish as before.' % keep.display_name)
            kept_old += len(old)
            continue
        keep, others = plans[0], plans[1:]
        names = ', '.join(others.mapped('display_name'))
        others.location_plan_ids.write({'consolidated_id': keep.id})
        others.unlink()
        keep.write({'state': 'submitted', 'first_approved_by_id': False, 'first_approved_on': False})
        keep._rebuild_lines()
        keep.message_post(body='Planning 4.0: the consolidated plans of the same period and start date are merged '
                               'here (%s). Waiting for the Manager.' % names)
        merged += len(others)
    _logger.info('Planning 4.0: %s consolidated plan(s) merged, %s kept as old plans.', merged, kept_old)


def _drafts(env):
    Plan = env['monthly.planning']
    drafts = Plan.search([('plan_kind', '=', 'location'), ('legacy', '=', False), ('state', '=', 'draft')],
                         order='from_date, id')
    gone = Plan
    for plan in drafts:
        if plan in gone:
            continue
        others = (drafts - gone - plan).filtered(
            lambda o: o.location_dest_id == plan.location_dest_id
            and o.from_date <= plan.to_date and o.to_date >= plan.from_date)
        if not others:
            continue
        mine = {line.product_id: line for line in plan.product_line_ids}
        for line in others.product_line_ids.filtered('requested_edited'):
            if line.product_id in mine and mine[line.product_id].requested_edited:
                mine[line.product_id].requested_qty += line.requested_qty
            elif line.product_id in mine:
                mine[line.product_id].write({'requested_qty': line.requested_qty, 'requested_edited': True})
            else:
                mine[line.product_id] = line.create({
                    'plan_id': plan.id, 'product_id': line.product_id.id, 'requested_qty': line.requested_qty,
                    'requested_edited': True})
        plan.message_post(body='Planning 4.0: one plan per location: %s merged here.'
                               % ', '.join(others.mapped('display_name')))
        gone |= others
    gone.unlink()
    (drafts - gone)._fill_lines(refresh=True)
    _logger.info('Planning 4.0: %s draft plan(s) merged, %s filled from what their location used.',
                 len(gone), len(drafts - gone))


def _schedule_names(env):
    """Schedule names were built from their programs ("Weekly plan: Welfare"). Rebuild the
    names still in that automatic form from their locations; names typed by hand are kept."""
    schedules = env['planning.schedule'].with_context(active_test=False).search([])
    auto = schedules.filtered(lambda s: ' plan: ' in (s.name or ''))
    auto._compute_name()
    _logger.info('Planning 4.0: %s schedule name(s) rebuilt from their locations.', len(auto))
    # consolidated plans were one per program: "Consolidated weekly plan 14 Dec 2026 · Welfare"
    renamed = 0
    for plan in env['monthly.planning'].search([('plan_kind', '=', 'consolidated'), ('legacy', '=', False)]):
        default = plan._default_name()
        if plan.name and plan.name != default and plan.name.startswith(default + ' · '):
            plan.name = default
            renamed += 1
    _logger.info('Planning 4.0: %s consolidated plan name(s) without their program.', renamed)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'planning_sync': True, 'tracking_disable': True})
    _central_store(env)
    _consolidated(env)
    _drafts(env)
    _schedule_names(env)
    cr.execute('DELETE FROM mail_followers WHERE res_model IN %s', (GONE,))
    cr.execute('DELETE FROM mail_activity WHERE res_model IN %s', (GONE,))
    cr.execute('DELETE FROM mail_message WHERE model IN %s', (GONE,))

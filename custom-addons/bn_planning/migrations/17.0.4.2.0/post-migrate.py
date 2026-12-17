"""Planning 4.2: each plan is for one program again.

For a database that already ran the first Planning 4.0 (its programs were
removed and come back with the module data): a plan whose name holds a program
name gets that program; a schedule without programs gets them all. Plans left
without one ask for it when they are next changed."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'planning_sync': True, 'planning_migration': True,
                                             'tracking_disable': True})
    programs = env['planning.program'].search([])
    found = 0
    plans = env['monthly.planning'].search([('program_id', '=', False), ('legacy', '=', False)])
    for plan in plans:
        name = (plan.name or '').lower()
        program = next((p for p in programs.sorted(lambda p: -len(p.name or '')) if p.name
                        and p.name.lower() in name), False)
        if program:
            plan.program_id = program
            found += 1
    schedules = env['planning.schedule'].with_context(active_test=False).search([])
    empty = schedules.filtered(lambda s: not s.program_ids)
    if programs and empty:
        empty.write({'program_ids': [(6, 0, programs.ids)]})
    _logger.info('Planning 4.2: %s plan(s) given their program from their name, %s left without; %s schedule(s) '
                 'given every program.', found, len(plans) - found, len(empty))

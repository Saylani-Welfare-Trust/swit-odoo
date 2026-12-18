"""Planning 4.4.

The monthly internal-transfer cron was removed in 3.0, but its server action
(kept by noupdate) stayed behind and still calls the removed
``_cron_generate_internal_transfers``. Remove it.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

STALE_ACTIONS = ['bn_planning.ir_cron_monthly_planning_internal_transfer_ir_actions_server']


def remove_stale_actions(env):
    removed = 0
    for xmlid in STALE_ACTIONS:
        action = env.ref(xmlid, raise_if_not_found=False)
        if action:
            # a cron still using it goes with it
            env['ir.cron'].sudo().with_context(active_test=False).search(
                [('ir_actions_server_id', '=', action.id)]).unlink()
            action.sudo().unlink()
            removed += 1
        module, name = xmlid.split('.')
        env['ir.model.data'].sudo().search([('module', '=', module), ('name', '=', name)]).unlink()
    return removed


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    removed = remove_stale_actions(env)
    if removed:
        _logger.info('Planning 4.4: removed %s stale server action(s)', removed)

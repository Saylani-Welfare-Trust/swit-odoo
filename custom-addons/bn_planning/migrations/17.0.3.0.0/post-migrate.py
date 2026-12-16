"""Planning 3.0, after the update: the manual goods lines of the plans that keep
working become their product lines (Requested Qty), cash lines leave the plans
(they are in the Cash Forecast only) and the internal transfer job goes."""
import logging
from collections import defaultdict

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'planning_sync': True, 'tracking_disable': True})
    cron = env.ref('bn_planning.ir_cron_monthly_planning_internal_transfer', raise_if_not_found=False)
    if cron:
        cron.unlink()
    cash = env['planning.line'].search([('kind', '=', 'cash'), ('is_auto', '=', True), ('plan_id', '!=', False)])
    cash.write({'plan_id': False})
    _logger.info('Planning 3.0: %s cash line(s) left their plans.', len(cash))
    plans = env['monthly.planning'].search([('legacy', '=', False), ('plan_kind', '=', 'location')])
    for plan in plans:
        quantities = defaultdict(float)
        for line in plan.manual_line_ids.filtered(lambda l: l.kind == 'goods' and l.product_id):
            quantities[line.product_id] += line.quantity
        existing = plan.product_line_ids.mapped('product_id')
        env['monthly.planning.product'].create([
            {'plan_id': plan.id, 'product_id': product.id, 'requested_qty': qty, 'requested_edited': True}
            for product, qty in quantities.items() if product not in existing])
    plans.with_context(planning_sync=True)._fill_forecast(refresh=False)
    _logger.info('Planning 3.0: %s plan(s) given their product lines.', len(plans))

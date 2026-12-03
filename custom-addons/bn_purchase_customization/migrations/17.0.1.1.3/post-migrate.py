"""Blanket Orders follow Odoo's own flow again; the agreement type says which
type is a Blanket Order (Blanket Order checkbox).

Until now every requisition went through the Purchase Request steps, whatever
its type (Odoo's Blanket Order could not be confirmed its own way), and the
requests made from Material Requests took the first type, often Blanket Order.
Those requests are Purchase Requests: they move to the Purchase Request type,
their state and RFQs unchanged, so the PR -> RFQ -> PO flow goes on. Only a
draft or cancelled one with a vendor (a Blanket Order being prepared) stays."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Type = env['purchase.requisition.type']
    Type._setup_agreement_types()
    target = Type._purchase_request_type()
    blanket_types = Type.with_context(active_test=False).search([('is_blanket_order', '=', True)])
    if not target or not blanket_types:
        return
    requests = env['purchase.requisition'].with_context(active_test=False).search([
        ('type_id', 'in', blanket_types.ids)])
    requests = requests.filtered(lambda r: not (r.state in ('draft', 'cancel') and r.vendor_id))
    if requests:
        # plain SQL: no onchange, no tracking, state and lines untouched
        cr.execute("UPDATE purchase_requisition SET type_id = %s WHERE id IN %s",
                   (target.id, tuple(requests.ids)))
        requests.invalidate_recordset(['type_id'])
        _logger.warning('Purchase Requests moved from the Blanket Order type to %s: %s',
                        target.name, ', '.join(requests.mapped('name')))

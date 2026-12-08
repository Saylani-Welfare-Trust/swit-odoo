import logging

from odoo import api, models

_logger = logging.getLogger(__name__)


class PosOrder(models.Model):
    _inherit = 'pos.order'

    @api.model
    def create_from_ui(self, orders, draft=False):
        """Donors created on the POS while offline come with their order: create
        them (or find the person already registered with the same mobile / CNIC)
        before the order, and tell the POS which contact each one became."""
        created = {}
        for order in orders:
            data = order.get('data', order)
            info = data.pop('bn_offline_partner', None)
            if info:
                data['partner_id'] = self._bn_offline_partner(info)
                created[data.get('name')] = {'ref': info.get('ref'), 'id': data['partner_id']}
            elif isinstance(data.get('partner_id'), int) and data['partner_id'] < 0:
                data['partner_id'] = False
        result = super().create_from_ui(orders, draft=draft)
        for res in result:
            if res.get('pos_reference') in created:
                res['bn_offline_partner'] = created[res['pos_reference']]
        return result

    @api.model
    def _bn_offline_partner(self, info):
        """The contact of a donor created offline: the one its first order made
        (same reference), else created as the POS creates a donor online."""
        Partner = self.env['res.partner']
        ref = info.get('ref')
        if ref:
            existing = Partner.with_context(active_test=False).search([('pos_offline_ref', '=', ref)], limit=1)
            if existing:
                return existing.id
        vals = dict(info.get('vals') or {})
        vals.pop('id', None)
        try:
            with self.env.cr.savepoint():
                partner = Partner.browse(Partner.create_from_ui(vals))
                if ref and not partner.pos_offline_ref:
                    partner.sudo().pos_offline_ref = ref
                return partner.id
        except Exception:
            # the donation is kept whatever happens to its donor
            _logger.exception("POS: the donor %r created offline could not be saved; order kept without donor",
                              vals.get('name'))
            return False

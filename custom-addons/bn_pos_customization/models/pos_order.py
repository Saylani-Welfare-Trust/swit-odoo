import copy
import logging
from functools import partial

from odoo import api, models

from .pos_order_trace import format_error

_logger = logging.getLogger(__name__)


class PosOrder(models.Model):
    _inherit = 'pos.order'

    @api.model
    def create_from_ui(self, orders, draft=False):
        """Every order the POS sends is tracked (bn.pos.order.trace) in its own
        transaction: when it reached the server, when it was saved (after the
        save is committed), or the error that stopped it, with a copy of the
        order data to send it again."""
        if draft:
            return self._bn_create_from_ui(orders, draft)
        Trace = self.env['bn.pos.order.trace']
        sent = copy.deepcopy(orders)
        Trace._in_own_transaction('_track', sent, 'received')
        try:
            result = self._bn_create_from_ui(orders, draft)
        except Exception as error:
            Trace._in_own_transaction('_track', sent, 'failed', error=format_error(error))
            raise
        self.env.cr.postcommit.add(partial(
            Trace._in_own_transaction, '_after_sync', [r['id'] for r in result], [Trace._uid_of(o) for o in sent]))
        return result

    @api.model
    def _bn_create_from_ui(self, orders, draft):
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

    def _get_valid_session(self, order):
        """Send Again (Order Tracking) of an order whose session is in Closing
        Control: the order goes into its own session, so that session's cash
        and payments include it and it can close. Only a Closed session sends
        it to a rescue session, as in standard Odoo."""
        if self.env.context.get('bn_resend_to_own_session'):
            session = self.env['pos.session'].browse(order['pos_session_id'])
            if session.state == 'closing_control':
                return session
        return super()._get_valid_session(order)

    def unlink(self):
        """A deleted order keeps its trace: who deleted it, when, and a copy."""
        self.env['bn.pos.order.trace'].sudo()._mark_deleted(self)
        return super().unlink()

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
                partner = self._bn_offline_partner_create(vals, info)
                if ref and not partner.pos_offline_ref:
                    partner.sudo().pos_offline_ref = ref
                return partner.id
        except Exception:
            # the donation is kept whatever happens to its donor
            _logger.exception("POS: the donor %r created offline could not be saved; order kept without donor",
                              vals.get('name'))
            return False

    @api.model
    def _bn_offline_partner_create(self, vals, info):
        """The contact of a donor created offline, as the POS creates one online
        (other kinds of contacts, e.g. patients, are created by their modules)."""
        Partner = self.env['res.partner']
        return Partner.browse(Partner.create_from_ui(vals))

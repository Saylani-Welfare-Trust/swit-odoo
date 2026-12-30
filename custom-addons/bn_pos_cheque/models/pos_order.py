import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .pos_cheque import POS_GROUP

_logger = logging.getLogger(__name__)


class POSOrder(models.Model):
    _inherit = 'pos.order'


    pos_cheque_id = fields.Many2one('pos.cheque', string="POS Cheque")
    # the bounced cheque order a "Settle Order" return gives back
    pos_cheque_order_id = fields.Integer('POS Cheque Order Id')

    bank_name = fields.Char('Bank Name')
    cheque_number = fields.Char('Cheque No')
    qr_code = fields.Char('QR Code No.')
    
    cheque_date = fields.Date('Cheque Date')

    bounce_count = fields.Integer(related='pos_cheque_id.bounce_count', string="Bounce Count", store=True)
    
    cheque_state = fields.Selection(related='pos_cheque_id.state', string="Cheque Status", store=True)


    def _order_fields(self, ui_order):
        res = super(POSOrder, self)._order_fields(ui_order)

        cheque_date = ui_order.get('cheque_date')
        parsed_date = False
        if cheque_date:
            try:
                parsed_date = fields.Date.to_date(cheque_date[:10])
            except Exception:
                parsed_date = False

        res.update({
            'pos_cheque_order_id': ui_order.get('pos_cheque_order_id') or False,
            'bank_name': ui_order.get('bank_name') or False,
            'cheque_number': ui_order.get('cheque_number') or False,
            'qr_code': ui_order.get('qr_code') or False,
            'cheque_date': parsed_date,
        })

        # a cheque return ("Settle Order" in the POS Cheque popup) gives the
        # bounced cheque back: nothing for treasury to clear, it reaches
        # Journal Transfer through the session's deposit slip instead
        cheque_number = ui_order.get('cheque_number')
        if cheque_number and not ui_order.get('qr_code') and not ui_order.get('pos_cheque_order_id'):
            cheque_vals = self._prepare_pos_cheque_vals(ui_order, {
                'bank_name': ui_order.get('bank_name') or False,
                'name': cheque_number,
                'date': parsed_date,
                # where it was taken; the order itself is linked once saved
                'pos_reference': ui_order.get('name') or False,
                'pos_session_id': ui_order.get('pos_session_id') or False,
            })
            # created for the cashier: POS users have no rights on pos.cheque
            res['pos_cheque_id'] = self.env['pos.cheque'].sudo().create(cheque_vals).id

        return res

    # ---------- Cheque orders are given back only by their bounce ----------
    # A cheque that bounces is settled at the POS ("Settle Order"): that return
    # is its refund. A second, ordinary refund would give the money back twice,
    # and a pending cheque has not paid anything yet. So, while its cheque is
    # not cleared, an order paid by cheque is refunded only by settling it.
    def _cheque_refund_block(self):
        """Why this order cannot be refunded the ordinary way, or False."""
        self.ensure_one()
        cheque = self.sudo().pos_cheque_id
        if not cheque or cheque.state == 'clear':
            return False
        if cheque.state == 'cancel':
            return _('%(order)s was paid by cheque %(cheque)s, already given back (settled) after it bounced.',
                     order=self.name, cheque=cheque.name)
        if cheque.state == 'bounce':
            return _('%(order)s was paid by cheque %(cheque)s, which bounced: it is given back with '
                     '"Settle Order" in POS Cheques, not refunded.', order=self.name, cheque=cheque.name)
        return _('%(order)s was paid by cheque %(cheque)s, not cleared yet: it cannot be refunded. If the '
                 'cheque bounces, it is given back with "Settle Order" in POS Cheques.',
                 order=self.name, cheque=cheque.name)

    def _check_cheque_refund(self):
        for order in self:
            reason = order._cheque_refund_block()
            if reason:
                raise UserError(reason)

    def _check_cheque_settle(self, return_reference=None):
        """A "Settle Order" return gives back this bounced cheque order, once."""
        self.ensure_one()
        cheque = self.sudo().pos_cheque_id
        if not cheque:
            raise UserError(_('%s was not paid by cheque: there is nothing to settle.') % self.name)
        # an earlier return first: it names where the money went
        domain = [('pos_cheque_order_id', '=', self.id), ('state', 'not in', ('draft', 'cancel'))]
        if return_reference:
            domain.append(('pos_reference', '!=', return_reference))
        done = self.sudo().search(domain, limit=1)
        if done:
            raise UserError(_('Cheque %(cheque)s of %(order)s was already settled by %(return)s.',
                              cheque=cheque.name, order=self.name, **{'return': done.name}))
        cheque._check_can_settle()

    @api.model
    def check_cheque_settle(self, orderid):
        """POS Cheques popup, before the return is built."""
        order = self._get_pos_cheque_order(orderid)
        try:
            order._check_cheque_settle()
        except UserError as error:
            return error.args[0]
        return False

    @api.model
    def _process_order(self, order, draft, existing_order):
        data = order.get('data') or {}
        settled = self.browse()
        settle_problem = False
        if not draft:
            if data.get('pos_cheque_order_id'):
                # The money of a "Settle Order" return is already given back at
                # the counter (maybe offline, at two counters): the return is
                # always kept, and what is wrong goes on the cheque order.
                settled = self.sudo().browse(data['pos_cheque_order_id']).exists()
                if not settled:
                    settle_problem = _('the cheque order it settles (id %s) does not exist anymore') % data['pos_cheque_order_id']
                else:
                    try:
                        settled._check_cheque_settle(return_reference=data.get('name'))
                    except UserError as error:
                        settle_problem = error.args[0]
        order_id = super()._process_order(order, draft, existing_order)
        if settle_problem:
            self.browse(order_id)._cheque_settle_problem(settled, settle_problem)
        elif settled and settled.pos_cheque_id.state == 'bounce':
            # the cheque is given back with the return, in the same save
            settled.pos_cheque_id.sudo().action_cancel()
            self.browse(order_id)._bn_return_cheque_in_its_session(settled)
        return order_id

    def _bn_return_cheque_in_its_session(self, settled):
        """A cheque given back ("Settle Order") is given back by the order's
        own payment methods (the cheque), never by cash: no money leaves the
        till. In the open session that took it, the session nets the cheque
        to nothing and makes no deposit line for it, the same as Cancel
        Cheque; in a later session the return makes a negative cheque line
        that takes the bounced cheque off its account. Returns True when the
        return was changed."""
        self.ensure_one()
        ret, order = self.sudo(), settled.sudo()
        session = order.session_id
        if ret.session_id.state == 'closed' or not order.pos_cheque_id:
            return False
        same_session = ret.session_id == session
        currency = session.currency_id
        given_back = {(p.payment_method_id, -p.amount) for p in ret.payment_ids if not currency.is_zero(p.amount)}
        wanted = {(p.payment_method_id, p.amount) for p in order.payment_ids if not currency.is_zero(p.amount)}
        if given_back == wanted or not wanted:
            return False
        missing = {method for method, _amount in wanted} - set(ret.session_id.config_id.payment_method_ids)
        if missing:
            body = _('Cheque %(cheque)s was given back by %(return)s in %(session)s, whose POS does not take %(methods)s: '
                     'it was not given back by the cheque. Correct it by hand.',
                     cheque=order.pos_cheque_id.name, session=ret.session_id.name,
                     methods=', '.join(method.name for method in missing), **{'return': ret.name})
            order.pos_cheque_id.message_post(body=body)
            ret.note = ('%s\n%s' % (ret.note or '', body)).strip()
            return False
        if currency.compare_amounts(ret.amount_total, -order.amount_total):
            # a part given back: what to give back by which method is not known
            body = _('Cheque %(cheque)s was given back by %(return)s in its own session %(session)s, but not in '
                     'full (%(amount)s of %(total)s): its deposit line stays at closing. Correct it by hand.',
                     cheque=order.pos_cheque_id.name, session=session.name, amount=ret.amount_total,
                     total=order.amount_total, **{'return': ret.name})
            order.pos_cheque_id.message_post(body=body)
            ret.note = ('%s\n%s' % (ret.note or '', body)).strip()
            return False
        before = ', '.join('%s %s' % (p.payment_method_id.name, p.amount) for p in ret.payment_ids)
        ret.payment_ids.unlink()
        now = fields.Datetime.now()
        for payment in order.payment_ids:
            ret.add_payment({
                'pos_order_id': ret.id,
                'amount': -payment.amount,
                'payment_method_id': payment.payment_method_id.id,
                'payment_date': now,
                'name': _('Cheque %s given back') % order.pos_cheque_id.name,
            })
        if same_session:
            body = _('Cheque %(cheque)s was given back by %(return)s in the session that took it (%(session)s): '
                     'the cheque never left the till, so the return gives it back by the cheque (was: %(before)s). '
                     'The session makes no deposit line for it.',
                     cheque=order.pos_cheque_id.name, session=session.name, before=before or '-', **{'return': ret.name})
        else:
            body = _('Cheque %(cheque)s was given back by %(return)s in %(session)s: no money leaves the till, so '
                     'the return gives it back by the cheque (was: %(before)s).',
                     cheque=order.pos_cheque_id.name, session=ret.session_id.name, before=before or '-',
                     **{'return': ret.name})
        order.pos_cheque_id.message_post(body=body)
        ret.note = ('%s\n%s' % (ret.note or '', body)).strip()
        return True

    def _cheque_settle_problem(self, settled, reason):
        """A cheque return that should not have been made: kept, with a note
        on its cheque's chatter and on the return itself, to recover the money."""
        self.ensure_one()
        _logger.warning("POS order %s: cheque return kept with a problem: %s", self.name, reason)
        body = _("Cheque return %(order)s (%(amount)s) was saved, but %(reason)s. "
                 "The money may have been given back twice: recover it or adjust.",
                 order=self.pos_reference or self.name, amount=self.amount_total, reason=reason)
        cheque = settled.sudo().pos_cheque_id
        if cheque:
            cheque.message_post(body=body)
        # orders have no chatter: the return keeps it in its internal note
        self.sudo().note = ('%s\n%s' % (self.note or '', body)).strip()

    def refund(self):
        self._check_cheque_refund()
        return super().refund()

    def action_cancel_cheque(self):
        """Order form: cancel its pending cheque (refunds the order)."""
        self.ensure_one()
        cheque = self.sudo().pos_cheque_id
        if not cheque:
            raise UserError(_('%s was not paid by cheque.') % self.name)
        return cheque.with_env(self.env).action_open_cancel_wizard()

    def _bn_cheque_cancel_refund(self, cheque, reason):
        """Refund this order, paid by the pending ``cheque`` now cancelled,
        in its own session (still open: the cheque is in the till). Each
        payment is given back by its own method, so the session takes
        nothing for the order and makes no deposit slip for the cheque.
        No CFO approval: cancelling the cheque is the decision. The refund
        carries the cheque (Cancelled) and the order it gives back."""
        self.ensure_one()
        order = self.sudo()
        refund = order.copy(order._prepare_refund_values(order.session_id))
        Lot = self.env['pos.pack.operation.lot'].sudo()
        for line in order.lines:
            lots = Lot
            for pack_lot in line.pack_lot_ids:
                lots |= pack_lot.copy()
            line.copy(line._prepare_refund_data(refund, lots))._onchange_amount_line_all()
        refund._onchange_amount_all()
        refund.write({
            'pos_cheque_id': cheque.id,
            'pos_cheque_order_id': order.id,
            'note': _('Cheque %(cheque)s cancelled before deposit: %(reason)s', cheque=cheque.name, reason=reason),
        })
        now = fields.Datetime.now()
        for payment in order.payment_ids:
            refund.add_payment({
                'pos_order_id': refund.id,
                'amount': -payment.amount,
                'payment_method_id': payment.payment_method_id.id,
                'payment_date': now,
                'name': _('Cheque %s cancelled') % cheque.name,
            })
        # what the order paid on its programs is undone by the cheque cancel, with its reason
        refund.with_context(bn_skip_program_undo=True).action_pos_order_paid()
        order.state = 'refund'
        return refund

    def _prepare_pos_cheque_vals(self, ui_order, vals):
        """Hook: program modules (bn_welfare, bn_medical_equipment ...) link
        the cheque to their record from ui_order['extra_data']."""
        return vals

    @api.model
    def sms_or_whatsapp_send_receipt(self, order_id):
        """POS calls this right after payment. A cheque order only has a
        provisional slip at that point: its receipt is sent when treasury
        clears the cheque (pos.cheque.action_clear)."""
        order = self.browse(order_id or [])[:1]
        if order.pos_cheque_id and order.pos_cheque_id.state != 'clear':
            return {'status': 'skipped', 'message': 'Receipt will be sent when the cheque is cleared'}
        if order.pos_cheque_order_id and order.cheque_number:
            return {'status': 'skipped', 'message': 'No receipt for a cheque return'}

        return super().sms_or_whatsapp_send_receipt(order_id)

    # ---------- POS Cheques popup (RPC) ----------
    STATUS_LABELS = {'draft': 'Pending', 'bounce': 'Bounce', 'clear': 'Cleared', 'cancel': 'Cancelled'}

    def _check_pos_cheque_access(self):
        if not self.env.user.has_group(POS_GROUP):
            raise AccessError(_('You are not allowed to manage POS cheques.'))

    def _cheque_order_domain(self, shop):
        # cheque returns carry the cheque number but have no pos.cheque
        return [('session_id.config_id', '=', shop), ('pos_cheque_id', '!=', False),
                ('cheque_state', 'not in', ['clear', 'cancel'])]

    def _cheque_order_data(self, orders):
        return [{
            "id": order.id,
            "name": order.name,
            "date": order.date_order,
            "ref": order.pos_reference,
            "customer": order.partner_id.name,
            "partner_id": order.partner_id.id,
            "amount": order.amount_total,
            "cheque_number": order.cheque_number,
            "bank_name": order.bank_name,
            "bounce_count": order.bounce_count,
            "status": self.STATUS_LABELS.get(order.cheque_state, order.cheque_state or ''),
        } for order in orders]

    @api.model
    def get_cheque_pos_order(self, shop, offset=0, limit=10):
        self._check_pos_cheque_access()
        Order = self.sudo()
        domain = self._cheque_order_domain(shop)
        orders = Order.search(domain, offset=offset, limit=limit)
        return {"orders": self._cheque_order_data(orders), "total_count": Order.search_count(domain)}

    @api.model
    def get_cheque_pos_order_specific(self, shop, text):
        self._check_pos_cheque_access()
        if not text:
            return self.get_cheque_pos_order(shop)
        orders = self.sudo().search(self._cheque_order_domain(shop) + [('cheque_number', '=', text.strip())])
        return {"orders": self._cheque_order_data(orders), "total_count": len(orders)}

    def _get_pos_cheque_order(self, orderid, shop=None):
        self._check_pos_cheque_access()
        order = self.sudo().browse(orderid).exists()
        if not order or not order.pos_cheque_id:
            raise UserError(_('This cheque order does not exist anymore.'))
        if shop and order.session_id.config_id.id != shop:
            raise UserError(_('This cheque was received at another POS.'))
        return order

    @api.model
    def redeposite_cheque(self, orderid, shop=None, offline_ref=False):
        """POS Cheques > Re-Deposit. Made offline, it is sent with its own
        reference when the connection is back: sent twice, applied once, and
        the reason is returned (not raised) when it can no longer be done."""
        try:
            order = self._get_pos_cheque_order(orderid, shop)
            cheque = order.pos_cheque_id.sudo()
            refs = (cheque.pos_redeposit_refs or '').split()
            if offline_ref and offline_ref in refs:
                return {"status": "success", "already": True}
            cheque.action_redeposit()
            if offline_ref:
                cheque.pos_redeposit_refs = ' '.join(refs + [offline_ref])
                cheque.message_post(body=_('Re-deposited at the POS while offline (%s).') % offline_ref)
        except UserError as error:
            if not offline_ref:
                raise
            return {"status": "error", "body": error.args[0]}
        return {"status": "success"}

    @api.model
    def bn_pos_cheque_orders(self, shop, session_id=False):
        """What the POS keeps to work offline: the open cheques of this shop
        (pending and bounced) with their lines, cheque details and donors, and
        the orders of this shop that cannot be refunded (cheque not cleared)."""
        if not self.env.user.has_group(POS_GROUP):
            # kept for offline use when the POS loads: a cashier without the right
            # gets nothing, without an access error logged on every POS load
            return {'no_access': True, 'orders': [], 'partners': []}
        self._check_pos_cheque_access()
        Order = self.sudo()
        orders = Order.search(self._cheque_order_domain(shop))
        entries = self._cheque_order_data(orders)
        for entry, order in zip(entries, orders):
            entry.update({
                'state': order.cheque_state,
                'cheque_date': order.cheque_date,
                'lines': [{'product_id': line.product_id.id, 'qty': line.qty,
                           'price_subtotal_incl': line.price_subtotal_incl} for line in order.lines],
                # a settled cheque is given back by these methods
                'payments': [{'payment_method_id': payment.payment_method_id.id, 'amount': payment.amount}
                             for payment in order.payment_ids],
            })
        partners = orders.partner_id
        session = self.env['pos.session'].browse(session_id).exists() if session_id else False
        if session:
            partner_fields = session._loader_params_res_partner()['search_params']['fields']
        else:
            partner_fields = ['name', 'mobile', 'phone', 'email']
        return {
            'orders': entries,
            'partners': partners.read(partner_fields) if partners else [],
        }

    @api.model
    def settle_cheque_order(self, orderid):
        """Called once the return order of a bounced cheque is paid: the
        cheque is given back to the donor."""
        try:
            order = self._get_pos_cheque_order(orderid)
            if order.pos_cheque_id.state != 'cancel':   # settled already when the return was saved
                order.pos_cheque_id.action_cancel()
        except (UserError, AccessError) as e:
            return {"status": "error", "body": str(e)}
        return {"status": "success", "body": _("Cheque Status has been updated successfully.")}

    def _pos_documents(self, extra_data):
        return super()._pos_documents(extra_data) + [self.pos_cheque_id]

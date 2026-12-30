import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.sql import column_exists

_logger = logging.getLogger(__name__)

TREASURY_GROUP = 'bn_pos_cheque.pos_cheque_menu_group'
POS_GROUP = 'bn_pos_cheque.pos_cheque_pos_action_group'
# who may cancel a cheque still in the till (not deposited yet)
CANCEL_GROUPS = (TREASURY_GROUP, 'point_of_sale.group_pos_manager')

# A cheque can bounce this many times; after that it can only be settled
# (given back to the donor) at the POS.
MAX_BOUNCES = 4

state_selection = [
    ('draft', 'Draft'),
    ('clear', 'Clear'),
    ('bounce', 'Bounce'),
    ('cancel', 'Cancelled'),
]

# pos.session._is_restricted_product() result -> slip type used on the closing screen
SLIP_TYPES = {1: 'restricted', 2: 'unrestricted', 0: 'neutral'}


class POSCheque(models.Model):
    _name = 'pos.cheque'
    _inherit = ['step.activity.mixin', 'mail.thread', 'mail.activity.mixin', 'pos.link.mixin']
    _description = "POS Cheque"
    _order = 'id desc'

    bank_id = fields.Many2one('account.journal', string="Bank")
    donor_id = fields.Many2one('res.partner', string="Donor", compute="_set_details", store=True)
    analytic_account_id = fields.Many2one('account.analytic.account', string="Analytic Account", compute="_set_details", store=True, index='btree_not_null')
    name = fields.Char('Cheque Number')
    state = fields.Selection(selection=state_selection, string="State", default='draft')
    order_reference = fields.Char('Order Reference', compute="_set_details", store=True)
    bank_name = fields.Char('Bank Name')
    date = fields.Date('Cheque Date', index=True)
    # re-deposits made offline at the POS and already applied (sent twice: once)
    pos_redeposit_refs = fields.Char('POS Re-Deposit References', copy=False, readonly=True)
    bounce_count = fields.Integer('Bounce Count')
    amount = fields.Float('Amount', compute="_set_details", store=True)
    # Program modules add their own values (bn_welfare, bn_medical_equipment)
    source_model = fields.Selection([], string="Source Type")

    move_id = fields.Many2one('account.move', string="Journal Entry", readonly=True)
    source_record_id = fields.Integer(string="Source Record ID")

    def init(self):
        super().init()
        # cheques taken before the link existed: their order is the one paid by
        # them (on a fresh install pos.order gets its column after this table)
        if not column_exists(self.env.cr, 'pos_order', 'pos_cheque_id'):
            return
        self.env.cr.execute("""
            UPDATE pos_cheque c SET pos_order_id = o.id
              FROM pos_order o
             WHERE o.pos_cheque_id = c.id AND c.pos_order_id IS NULL
        """)

    # computed again once the order is saved and linked: the cheque is created
    # while the order is being made, before it exists
    @api.depends('pos_order_id', 'pos_order_id.partner_id', 'pos_order_id.analytic_account_id',
                 'pos_order_id.name', 'pos_order_id.date_order', 'pos_order_id.amount_total',
                 'pos_order_id.payment_ids.amount', 'pos_order_id.payment_ids.payment_method_id')
    def _set_details(self):
        for rec in self:
            rec.donor_id = None
            rec.analytic_account_id = None
            rec.amount = 0
            rec.order_reference = ''
            pos_order = rec._get_pos_order()
            if pos_order:
                rec.donor_id = pos_order.partner_id.id
                rec.analytic_account_id = pos_order.analytic_account_id.id
                # the part paid by cheque (an order can be split over methods)
                payment = rec._cheque_payment(pos_order)
                rec.amount = payment.amount if payment else pos_order.amount_total
                branch_code = pos_order._branch_code()
                company = pos_order.company_id.name[:3].upper()
                order_date = pos_order.date_order and pos_order.date_order.year or ''
                order_ref = pos_order.name and pos_order.name[-4:] or '0000'
                rec.order_reference = f'{branch_code}-{company}-{order_date}-{order_ref}'

    def _get_pos_order(self):
        self.ensure_one()
        if self.pos_order_id:
            return self.pos_order_id.sudo()
        if not self.id:
            return self.env['pos.order']
        return self.env['pos.order'].sudo().search([('pos_cheque_id', '=', self.id)], limit=1)

    @api.model
    def _cheque_payment(self, order):
        """The payment of `order` made by cheque: a Cheque payment method,
        else a bank-type one, else its only payment."""
        payments = order.payment_ids
        return (payments.filtered(lambda p: 'cheque' in (p.payment_method_id.name or '').lower())[:1]
                or payments.filtered(lambda p: p.payment_method_id.type == 'bank')[:1]
                or payments[:1])

    def action_show_pos_order(self):
        self.ensure_one()
        return {
            'name': 'POS Order',
            'type': 'ir.actions.act_window',
            'res_model': 'pos.order',
            'context': {'edit': '0', 'delete': '0'},
            'view_mode': 'form',
            'res_id': self._get_pos_order().id,
            'target': 'new',
        }

    def action_print_receipt(self):
        """Donation receipt of the linked POS order. Only once the cheque is
        cleared - until then the donor holds the provisional slip from POS."""
        self.ensure_one()
        if self.state != 'clear':
            raise ValidationError('The donation receipt can be printed only after the cheque is cleared.')

        pos_order = self._get_pos_order()
        if not pos_order:
            raise ValidationError('No POS order is linked to this cheque.')

        # the clean (non-duplicate) receipt, same one the donor gets on WhatsApp
        action = self.env.ref('bn_pos_order.pos_whatsapp_donation_receipt_report').report_action(pos_order)
        action['name'] = 'Donation Receipt'
        return action

    def _send_clear_notification(self):
        """WhatsApp / SMS the donation receipt of the linked POS order. POS
        holds this message back for cheque orders until the cheque is cleared
        (see pos.order.sms_or_whatsapp_send_receipt)."""
        self.ensure_one()
        pos_order = self._get_pos_order()
        if not pos_order:
            return

        # a failed message must never block the clearing itself
        try:
            with self.env.cr.savepoint():
                pos_order.send_whatsapp_after_payment(pos_order.id)
        except Exception as e:
            _logger.error('Cheque %s: clear notification failed: %s', self.name, str(e))

    # ---------- ACCOUNTING ----------
    def _get_clearing_account(self, order, payment):
        """Account the cheque sits in until it is cleared: the company's
        *Cheque Clearing Account* if set, else the receivable account the
        session closing posted the cheque to (bn_closing_session)."""
        company = order.company_id
        if company.pos_cheque_clearing_account_id:
            return company.pos_cheque_clearing_account_id
        session = order.session_id
        payment_method = payment.payment_method_id
        amounts = {}
        for line in order.lines:
            slip_type = SLIP_TYPES[session._is_restricted_product(line.product_id)]
            amounts[slip_type] = amounts.get(slip_type, 0.0) + line.price_subtotal_incl
        slip_type = max(amounts, key=amounts.get) if amounts else 'neutral'
        getter = {
            'restricted': session._get_restricted_receivable_account,
            'unrestricted': session._get_unrestricted_receivable_account,
            'neutral': session._get_neutral_receivable_account,
        }[slip_type]
        return (getter(payment_method)
                or payment_method.outstanding_account_id
                or company.account_journal_payment_debit_account_id)

    def _create_bank_deposit_entry(self):
        """Move the cheque amount from the clearing account to the bank of
        the deposit (Treasury > POS Cheque > Deposit to Bank)."""
        self.ensure_one()
        if self.move_id:
            return
        if not self.bank_id:
            raise UserError(_('Select the bank the cheque %s was deposited to (Deposit to Bank) before clearing it.') % self.name)

        order = self._get_pos_order()
        if not order or not order.payment_ids:
            _logger.warning("No POS order or payments found for cheque %s", self.name)
            return

        # the cheque payment of the order (an order can be split over methods)
        cheque_payment = self._cheque_payment(order)
        if self.amount <= 0:
            raise UserError(_('Cheque %s has no amount: check its POS order %s.') % (self.name, order.name))

        clearing_account = self._get_clearing_account(order, cheque_payment)
        bank_account = self.bank_id.default_account_id
        if not clearing_account or not bank_account:
            raise UserError(_(
                "Cannot post the deposit of cheque %s: the bank journal needs a default account, and a "
                "Cheque Clearing Account (Accounting settings) or the payment method's receivable account "
                "must be set.") % self.name)

        analytic_dist = {str(self.analytic_account_id.id): 100} if self.analytic_account_id else {}
        partner_id = self.donor_id.id or False
        label = _("Cheque Deposit %s") % self.name
        move = self.env['account.move'].with_context(default_source_record_ref='%s,%s' % (self[:1]._name, self[:1].id)).sudo().create({
            'move_type': 'entry',
            'journal_id': self.bank_id.id,
            'date': fields.Date.context_today(self),
            'ref': f"{label} - {order.name}",
            'partner_id': partner_id,
            'line_ids': [
                (0, 0, {'name': label, 'account_id': bank_account.id, 'debit': self.amount, 'credit': 0.0,
                        'partner_id': partner_id, 'analytic_distribution': analytic_dist}),
                (0, 0, {'name': label, 'account_id': clearing_account.id, 'debit': 0.0, 'credit': self.amount,
                        'partner_id': partner_id, 'analytic_distribution': analytic_dist}),
            ],
        })
        move.action_post()
        self.move_id = move.id
        self._reconcile_clearing(order, clearing_account)

    def _reconcile_clearing(self, order, clearing_account):
        """Match the deposit's clearing line with the receivable line of the
        same donor and amount: of the session's closing entry first. That
        entry may still be a draft (Accounts post it after checking it): the
        match is then made when they post it (pos.session)."""
        self.ensure_one()
        move = self.move_id
        partner_id = self.donor_id.id or False
        if move and clearing_account.reconcile:
            clearing_line = move.line_ids.filtered(lambda l: l.account_id == clearing_account and not l.reconciled)
            if not clearing_line:
                return
            domain = [
                ('account_id', '=', clearing_account.id),
                # the closing's deposit line of the cheque has no donor on it
                ('partner_id', 'in', [partner_id, False]),
                ('debit', '=', self.amount),
                ('reconciled', '=', False),
                ('parent_state', '=', 'posted'),
            ]
            # the line of this cheque's own session closing first, not another
            # cheque of the same donor and amount
            session_move = order.session_id.move_id
            pos_line = session_move and self.env['account.move.line'].sudo().search(
                domain + [('move_id', '=', session_move.id), ('pos_cheque_id', '=', self.id)], limit=1)
            if not pos_line and session_move:
                pos_line = self.env['account.move.line'].sudo().search(
                    domain + [('move_id', '=', session_move.id)], order='partner_id, id', limit=1)
            if not pos_line:
                # elsewhere: only an item of the donor
                pos_line = self.env['account.move.line'].sudo().search(
                    [term for term in domain if term[0] != 'partner_id'] + [('partner_id', '=', partner_id)],
                    order='date, id', limit=1) if partner_id else pos_line
            if pos_line:
                (clearing_line + pos_line).reconcile()

    # ---------- LIFECYCLE ----------
    # Program modules (bn_advance_donation, bn_microfinance, bn_welfare,
    # bn_medical_equipment, bn_livestock_slaugther ...) extend action_clear /
    # action_bounce / action_cancel for their own records.
    def _check_cheque_state(self, allowed, action):
        labels = dict(state_selection)
        for rec in self:
            if rec.state not in allowed:
                raise UserError(_('"%(action)s" is not possible for cheque %(name)s in status "%(state)s".') % {
                    'action': action, 'name': rec.name, 'state': labels.get(rec.state, rec.state)})

    def _check_treasury(self):
        if not self.env.su and not self.env.user.has_group(TREASURY_GROUP):
            raise AccessError(_('Only Treasury users can clear or bounce cheques.'))

    def action_clear(self):
        self._check_treasury()
        self._check_cheque_state(('draft', 'bounce'), _('Clear'))
        for rec in self:
            if rec.bounce_count >= MAX_BOUNCES:
                raise UserError(_('Cheque %s bounced %s times: settle it at the POS instead.') % (rec.name, rec.bounce_count))
            rec._create_bank_deposit_entry()
            rec.state = 'clear'
            rec._send_clear_notification()
        # Journal Transfer (when installed) picks up the new POS entries at once
        if 'journal.transfer' in self.env:
            try:
                with self.env.cr.savepoint():
                    self.env['journal.transfer'].sudo()._pull_pos_entries()
            except Exception as e:
                _logger.error("Journal Transfer pull after clearing cheques %s failed: %s", self.mapped('name'), e)
        return True

    def _check_can_settle(self):
        """Given back at the POS ("Settle Order"): only a bounced cheque."""
        self._check_cheque_state(('bounce',), _('Settle'))

    def _check_not_refunded(self):
        """A cheque whose order was already refunded cannot bounce: its
        bounce would give the money back a second time."""
        for rec in self:
            order = rec.sudo().pos_order_id
            refunds = order.lines.refund_orderline_ids.order_id.filtered(lambda o: o.state != 'cancel') if order else False
            if refunds:
                raise UserError(_('Cheque %(cheque)s cannot bounce: its order %(order)s was already refunded (%(refund)s).',
                                  cheque=rec.name, order=order.name, refund=', '.join(refunds.mapped('name'))))

    def action_bounce(self):
        self._check_treasury()
        self._check_cheque_state(('draft',), _('Bounce'))
        self._check_not_refunded()
        for rec in self:
            if rec.bounce_count >= MAX_BOUNCES:
                raise UserError(_('A cheque cannot bounce more than %s times.') % MAX_BOUNCES)
            rec.bounce_count += 1
            rec.state = 'bounce'
        return True

    def action_redeposit(self):
        """A bounced cheque presented again (POS Cheques > Re-Deposit)."""
        self._check_cheque_state(('bounce',), _('Re-Deposit'))
        for rec in self:
            if rec.bounce_count >= MAX_BOUNCES:
                raise UserError(_('Cheque %s bounced %s times: settle it instead.') % (rec.name, rec.bounce_count))
            rec.state = 'draft'
        return True

    # ---------- CANCEL A PENDING CHEQUE (before it is deposited) ----------
    # While the session that took the cheque is still open, the cheque is in
    # the till: cancelling it refunds its order in that same session, so the
    # session takes nothing for it and no deposit slip is made for it. Once
    # the session is closed the cheque went to the bank: it clears or
    # bounces, and a bounced cheque is given back with "Settle Order".
    def _check_can_cancel_pending(self):
        if not self.env.su and not any(self.env.user.has_group(group) for group in CANCEL_GROUPS):
            raise AccessError(_('Only Treasury users or Point of Sale Administrators can cancel a cheque.'))
        self._check_cheque_state(('draft',), _('Cancel'))
        for rec in self:
            order = rec._get_pos_order()
            if not order:
                raise UserError(_('Cheque %s has no POS order: there is nothing to refund.') % rec.name)
            if order.session_id.state == 'closed':
                raise UserError(_(
                    'Cheque %(cheque)s cannot be cancelled: its session %(session)s is closed, so the cheque '
                    'was deposited with it. Mark it Bounced if the bank refuses it, then give it back with '
                    '"Settle Order" at the POS.', cheque=rec.name, session=order.session_id.name))
            if order.state not in ('paid', 'done', 'invoiced'):
                raise UserError(_('Cheque %(cheque)s cannot be cancelled: its order %(order)s is "%(state)s".',
                                  cheque=rec.name, order=order.name,
                                  state=dict(order._fields['state']._description_selection(self.env)).get(order.state)))
            rec._check_not_refunded()

    def action_cancel_pending(self, reason):
        """Cancel pending cheques: each order is refunded in its own session,
        what its programs recorded is undone, and the cheque is Cancelled.
        Returns the refund orders."""
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_('Give the reason the cheque is cancelled.'))
        self._check_can_cancel_pending()
        refunds = self.env['pos.order']
        for rec in self:
            order = rec._get_pos_order()
            refund = order._bn_cheque_cancel_refund(rec, reason)
            rec.sudo().write({'state': 'cancel'})
            order._bn_undo_programs(_('cheque %(cheque)s cancelled before deposit: %(reason)s',
                                      cheque=rec.name, reason=reason))
            rec.sudo().message_post(author_id=self.env.user.partner_id.id, body=_(
                'Cheque cancelled before deposit by %(user)s: %(reason)s. Order %(order)s was refunded by '
                '%(refund)s in session %(session)s; the session takes nothing for this cheque.',
                user=self.env.user.name, reason=reason, order=order.name, refund=refund.name,
                session=order.session_id.name))
            refunds |= refund
        return refunds

    def action_open_cancel_wizard(self):
        self.ensure_one()
        self._check_can_cancel_pending()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Cancel Cheque %s') % self.name,
            'res_model': 'pos.cheque.cancel.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_cheque_id': self.id},
        }

    def action_cancel(self):
        """Settled at the POS: the cheque is given back to the donor. Only a
        bounced cheque: a pending one is cancelled with action_cancel_pending.
        What its order paid on its programs is undone (what the bounce already
        reset is not reset again); when that cannot be done the settlement is
        kept (the cheque is given back) and the cheque and order say why."""
        self._check_can_settle()
        self.write({'state': 'cancel'})
        for rec in self:
            order = rec._get_pos_order()
            if not order:
                continue
            reason = _('cheque %s bounced and was given back (settled)') % rec.name
            try:
                with self.env.cr.savepoint():
                    order.with_context(bn_after_bounce=True)._bn_undo_programs(reason)
            except UserError as error:
                note = _('Cheque %(cheque)s was settled, but what its order %(order)s paid on its programs could '
                         'not be undone: %(error)s Correct it by hand.',
                         cheque=rec.name, order=order.name, error=error.args[0])
                rec.sudo().message_post(body=note)
                order.sudo()._bn_program_note(rec, note)
        return True

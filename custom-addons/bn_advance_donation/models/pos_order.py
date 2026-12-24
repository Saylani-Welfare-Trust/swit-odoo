from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_compare

import logging
_logger = logging.getLogger(__name__)

PAID_STATES = ('paid', 'done', 'invoiced')

# the extra_data key of an order settled against an open contract (see advance_donation_open_contract.py)
POS_KEY = 'advance_donation_oc'
# the extra_data key of an order whose money (Advance Donation products) is deposited to an open contract
DEPOSIT_KEY = 'advance_donation_oc_deposit'


class PosOrder(models.Model):
    _inherit = 'pos.order'

    advance_donation_id = fields.Many2one(
        'advance.donation', 'Open Contract', readonly=True, copy=False, index='btree_not_null',
        help='The open contract that paid this order (Advance Donation payment method).')
    advance_donation_deposit_id = fields.Many2one(
        'advance.donation', 'Deposited To', readonly=True, copy=False, index='btree_not_null',
        help='The open contract this order\'s money was given for: its advance donation receipts are added '
             'to it (cash: when the order is saved, cheque: when the cheque is cleared).')
    advance_donation_register_name = fields.Char(
        'Register Name (Open Contract)', readonly=True, copy=False,
        help='The name entered on the POS Open Contract form, for the contract it used or was deposited to.')

    @api.model
    def _process_order(self, order, draft, existing_order):
        """Cash advance donations get their paid receipt as soon as the POS
        order is saved. Cheque ones get it when the cheque is cleared
        (pos.cheque.action_clear). An order paid from an open contract makes
        the contract's lines (also when it is sent later, offline)."""
        order_id = super()._process_order(order, draft, existing_order)
        pos_order = self.browse(order_id)
        if pos_order.state in ('paid', 'done', 'invoiced'):
            extra = (order.get('data') or {}).get('extra_data') or {}
            if not draft:
                register = ((extra.get(POS_KEY) or extra.get(DEPOSIT_KEY) or {}).get('register_name') or '').strip()
                if register and not pos_order.advance_donation_register_name:
                    pos_order.sudo().advance_donation_register_name = register
                pos_order.sudo()._bn_oc_deposit_set(extra.get(DEPOSIT_KEY) or {})
            pos_order.sudo()._create_cash_advance_donation_receipts()
            if not draft:
                pos_order.sudo()._bn_oc_apply(extra.get(POS_KEY) or {})
                pos_order.sudo()._bn_oc_deposit_apply()
        return order_id

    # ------------------------------------------------------------------
    # Deposit to an open contract (the donor gives the money at the POS)
    # ------------------------------------------------------------------
    def _bn_oc_deposit_set(self, data):
        """The contract the POS chose for this order's money; what is wrong is noted, the order is kept."""
        self.ensure_one()
        contract_id = int((data or {}).get('id') or 0)
        if not contract_id or self.advance_donation_deposit_id:
            return
        contract = self.env['advance.donation'].sudo().browse(contract_id).exists()
        problem = False
        if not contract:
            problem = _('The open contract chosen for the deposit does not exist any more.')
        elif contract.donor_id != self.partner_id:
            problem = _('%(name)s belongs to %(donor)s, not to the order\'s customer %(customer)s.') % {
                'name': contract.name, 'donor': contract.donor_id.display_name,
                'customer': self.partner_id.display_name or '-'}
        elif not self.lines.filtered(lambda l: l.product_id.is_advance_donation and l.price_subtotal_incl > 0):
            problem = _('The order has no Advance Donation product: nothing to deposit to %s.') % contract.name
        elif self.payment_ids.payment_method_id.filtered('is_advance_donation'):
            problem = _('A deposit to %s cannot be paid from an open contract.') % contract.name
        if problem:
            self._bn_program_note(contract, _('Deposit not added: %s') % problem)
            if contract:
                contract.message_post(body=_('POS order %(order)s: deposit not added: %(why)s') % {
                    'order': self.pos_reference or self.name, 'why': problem})
            return
        self.advance_donation_deposit_id = contract

    def _bn_oc_deposit_apply(self):
        """The order's paid advance donation receipts not used yet go to its
        deposit contract; if that cannot be done they stay free (Add Payment
        by hand) and the reason is noted."""
        Receipt = self.env['advance.donation.receipt'].sudo()
        Usage = self.env['advance.donation.slip.usage'].sudo()
        for order in self.sudo().filtered('advance_donation_deposit_id'):
            contract = order.advance_donation_deposit_id
            receipts = Receipt.search([('pos_order_id', '=', order.id), ('state', '=', 'paid')])
            used = Usage.search([('donation_slip_id', 'in', receipts.ids)]).donation_slip_id
            receipts = receipts.filtered(lambda r: r not in used and not r.donation_id)
            if not receipts:
                continue
            reference = order.pos_reference or order.name
            try:
                with self.env.cr.savepoint():
                    contract._oc_pos_deposit(receipts, reference)
            except UserError as error:
                _logger.warning("POS order %s: deposit not added to %s: %s", order.name, contract.name, error)
                order._bn_program_note(contract, _('Deposit not added: %s') % error.args[0])
                contract.message_post(body=_('POS order %(order)s: deposit not added: %(why)s') % {
                    'order': reference, 'why': error.args[0]})

    # ------------------------------------------------------------------
    # Open contract settlement
    # ------------------------------------------------------------------
    def _bn_oc_amount(self):
        """What the order paid with the Advance Donation payment method."""
        self.ensure_one()
        return sum(self.payment_ids.filtered(lambda p: p.payment_method_id.is_advance_donation).mapped('amount'))

    def _bn_oc_apply(self, data):
        """Settle the order against its open contract; the order is kept
        whatever happens (the goods were given): what could not be settled
        is noted on the order (Program Payment Audit) and on the contract."""
        self.ensure_one()
        contract = self.env['advance.donation'].sudo().browse(int((data or {}).get('id') or 0)).exists()
        amount = self._bn_oc_amount()
        if not contract and self.currency_id.compare_amounts(amount, 0.0) <= 0:
            return
        try:
            with self.env.cr.savepoint():
                self._bn_oc_settle(contract, amount)
        except UserError as error:
            _logger.warning("POS order %s: open contract not settled: %s", self.name, error)
            self._bn_program_note(contract, error.args[0])
            if contract:
                contract.message_post(body=_('POS order %(order)s (%(amount)s) was not settled: %(why)s') % {
                    'order': self.name, 'amount': amount, 'why': error.args[0]})

    def _bn_oc_settle(self, contract, amount):
        self.ensure_one()
        currency = self.currency_id
        Line = self.env['advance.donation.lines'].sudo().with_context(ad_oc_pos_settlement=True)
        if Line.search_count([('pos_order_id', '=', self.id)]):
            return  # already settled (order sent twice)
        if currency.compare_amounts(amount, 0.0) <= 0:
            if contract:
                self.advance_donation_id = contract
            return
        if not contract:
            raise UserError(_('Paid with the Advance Donation payment method without an open contract.'))
        # one order at a time on a contract: two counters cannot use the same balance
        self.env.cr.execute('SELECT id FROM advance_donation WHERE id = %s FOR UPDATE', [contract.id])
        contract.invalidate_recordset()
        contract.advance_donation_lines.invalidate_recordset()
        if not contract.is_pos_open_contract or contract.state != 'approved' or contract.is_closed:
            raise UserError(_('%s is not an approved, open contract settled in the POS.') % contract.name)
        if contract.donor_id != self.partner_id:
            raise UserError(_('%(name)s belongs to %(donor)s, not to the order\'s customer %(customer)s.') % {
                'name': contract.name, 'donor': contract.donor_id.display_name,
                'customer': self.partner_id.display_name or '-'})
        check = contract._oc_check_amount(amount)
        if check['status'] == 'block':
            # checked on the POS when it was paid: another order used the amount meanwhile
            self._bn_program_note(contract, _('Settled beyond what the contract allowed: %s') % check['message'])

        self.advance_donation_id = contract
        # the contract's category lists what it gives: anything else is noted (the goods were given)
        allowed = contract.category_id.category_lines.product_id
        outside = self.lines.filtered(lambda l: allowed and l.product_id not in allowed
                                      and currency.compare_amounts(l.price_subtotal_incl, 0.0) > 0).product_id
        if outside:
            self._bn_program_note(contract, _('%(products)s not in the products of %(category)s') % {
                'products': ', '.join(outside.mapped('display_name')),
                'category': contract.category_id.display_name})
        balance = max(contract.oc_balance, 0.0)
        left = amount
        serial = len(contract.advance_donation_lines)
        date = self.date_order.date() if self.date_order else fields.Date.context_today(self)
        reference = self.pos_reference or self.name
        for line in self.lines.filtered(lambda l: currency.compare_amounts(l.price_subtotal_incl, 0.0) > 0).sorted('id'):
            if currency.compare_amounts(left, 0.0) <= 0:
                break
            use = min(line.price_subtotal_incl, left)
            paid = min(balance, use)
            serial += 1
            qty = line.qty
            ad_line = Line.create({
                'advance_donation_id': contract.id,
                'serial_no': str(serial),
                'product_id': line.product_id.id,
                'quantity': int(qty) if float(qty).is_integer() and qty > 0 else 1,
                'description': ' - '.join(filter(None, [
                    '%s x %s' % (line.full_product_name or line.product_id.display_name, ('%g' % qty)),
                    (line.customer_note or '').strip()])),
                'comment': reference,
                'amount': use,
                'paid_amount': paid,
                'remaining_amount': use - paid,
                'disbursed_amount': use,
                'is_disbursed': True,
                'disbursement_date': date,
                'date': date,
                'pos_order_id': self.id,
                'pos_order_line_id': line.id,
                'register_name': self.advance_donation_register_name or False,
            })
            self.env['advance.donation.disbursement.line'].sudo().create({
                'advance_donation_id': contract.id,
                'advance_donation_line_id': ad_line.id,
                'product_id': line.product_id.id,
                'date': date,
                'total_amount': line.price_subtotal_incl,
                'advance_amount': use,
                'disbursed_amount': use,
                'disbursed_record': reference,
                'pos_order_id': self.id,
            })
            balance -= paid
            left -= use
        if currency.compare_amounts(left, 0.0) > 0:
            raise UserError(_('The Advance Donation payment (%(amount)s) is more than the order\'s products '
                              '(%(left)s left over).') % {'amount': amount, 'left': left})
        # the lines the contract paid are its program lines: a refund gives all of them back, or none
        settled = Line.search([('pos_order_id', '=', self.id)]).pos_order_line_id
        settled.filtered(lambda l: not l.bn_program).write({'bn_program': POS_KEY})
        contract.message_post(body=_('POS order %(order)s settled %(amount)s.') % {
            'order': reference, 'amount': amount})

    def _is_paid_in_cash(self):
        self.ensure_one()
        payment_method = self.payment_ids[:1].payment_method_id
        return bool(payment_method) and (payment_method.is_cash_count or 'cash' in (payment_method.name or '').lower())

    def _bn_linked_advance_donation_receipts(self):
        """{order id: its advance donation receipts}, however they were linked:
        the order, its POS reference, the receipt number it kept as Source
        Document (receipts made by the payment screen) or the POS-<reference>
        cheque number of the oldest cheque receipts. Cancelled ones count:
        their money was given back."""
        refs = {order.pos_reference for order in self if order.pos_reference}
        names = {order.source_document for order in self if order.source_document}
        cheques = {'POS-%s' % ref for ref in refs}
        domain = [('pos_order_id', 'in', self.ids)]
        for field, values in (('pos_reference', refs), ('name', names), ('cheque_number', cheques)):
            if values:
                domain = ['|', (field, 'in', list(values))] + domain
        by_key = defaultdict(lambda: self.env['advance.donation.receipt'])
        for receipt in self.env['advance.donation.receipt'].sudo().search(domain):
            for key in (('order', receipt.pos_order_id.id), ('ref', receipt.pos_reference),
                        ('name', receipt.name), ('cheque', receipt.cheque_number)):
                if key[1]:
                    by_key[key] |= receipt
        result = {}
        for order in self:
            keys = [('order', order.id)]
            if order.pos_reference:
                keys += [('ref', order.pos_reference), ('cheque', 'POS-%s' % order.pos_reference)]
            if order.source_document:
                keys.append(('name', order.source_document))
            result[order.id] = self.env['advance.donation.receipt'].sudo().union(*(by_key[key] for key in keys))
        return result

    def _create_cash_advance_donation_receipts(self):
        Receipt = self.env['advance.donation.receipt']
        created = Receipt
        linked = self._bn_linked_advance_donation_receipts()
        for order in self:
            donation_lines = order.lines.filtered(
                lambda l: l.product_id._bn_is_donor_account() and l.price_subtotal_incl > 0
            )
            if not donation_lines or not order._is_paid_in_cash() \
                    or order.payment_ids.payment_method_id.filtered('is_advance_donation'):
                continue
            if linked[order.id]:
                continue
            for line in donation_lines:
                receipt = Receipt.create({
                    'payment_type': 'cash',
                    'amount': line.price_subtotal_incl,
                    'product_id': line.product_id.id,
                    'donor_id': order.partner_id.id,
                    'date': order.date_order.date() if order.date_order else fields.Date.today(),
                    'pos_order_id': order.id,
                    'pos_session_id': order.session_id.id,
                    'pos_reference': order.pos_reference,
                    'remarks': f'From POS Order {order.name}',
                })
                receipt.action_paid()
                created |= receipt
        return created

    def action_sync_advance_donation_receipts(self):
        """Backfill advance.donation.receipt records for cash POS orders that
        sold an advance-donation product but never got a receipt."""
        # the receipts are created as superuser: Advance Donation managers only (also over RPC)
        if not self.env.su and not self.env.user.has_group('bn_advance_donation.group_adv_don_manager'):
            raise AccessError(_("Only Advance Donation managers can sync the missing receipts."))
        orders = self if self else self.search([
            ('lines.product_id.is_advance_donation', '=', True),
            ('state', 'in', ['paid', 'done', 'invoiced']),
        ])
        created = orders.sudo()._create_cash_advance_donation_receipts()
        _logger.info("Advance donation receipt sync: created %s receipt(s).", len(created))
        return created

    # ------------------------------------------------------------------
    # Donor A/c orders that never got their advance donation receipt
    # ------------------------------------------------------------------
    def _bn_donor_account_amounts(self):
        """[(line, amount)]: the order's Donor A/c lines and what of each the
        donor kept (paid refunds taken off)."""
        self.ensure_one()
        currency = self.currency_id
        result = []
        for line in self.lines.filtered(lambda l: l.product_id._bn_is_donor_account() and l.qty > 0
                                        and currency.compare_amounts(l.price_subtotal_incl, 0.0) > 0):
            refunded = -sum(line.refund_orderline_ids.filtered(
                lambda r: r.order_id.state in PAID_STATES).mapped('qty'))
            kept = line.qty - refunded
            if float_compare(kept, 0.0, precision_digits=4) <= 0:
                continue
            amount = line.price_subtotal_incl if float_compare(kept, line.qty, precision_digits=4) >= 0 \
                else currency.round(line.price_subtotal_incl * kept / line.qty)
            result.append((line, amount))
        return result

    def _bn_donor_account_receipt_vals(self):
        """(receipt values, False) for how the order's money came, or (False,
        why no receipt is made for it)."""
        self.ensure_one()
        if self.payment_ids.payment_method_id.filtered('is_advance_donation'):
            return False, _('paid from an open contract')
        date = fields.Date.context_today(self, self.date_order) if self.date_order else fields.Date.context_today(self)
        cheque = self.pos_cheque_id
        if cheque:
            if cheque.state != 'clear':
                # pending: its receipt is made when treasury clears it
                return False, _('cheque not cleared')
            return {'payment_type': 'cheque', 'cheque_number': cheque.name, 'cheque_date': cheque.date,
                    'date': cheque.move_id.date or date}, False
        if self._is_paid_in_cash():
            return {'payment_type': 'cash', 'date': date}, False
        if self.payment_ids:
            # bank / QR at the counter: the money went straight into the bank
            return {'payment_type': 'directdeposit', 'date': date}, False
        return False, _('no payment')

    def action_sync_donor_account_receipts(self):
        """Action menu of POS Orders: the paid orders with a Donor A/c
        (advance donation) line that have no advance donation receipt get it,
        paid, one per line, as the POS makes them now: cash orders, cleared
        cheques, and bank / QR payments (Direct Deposit). Orders given back
        (refund, cancelled or settled cheque), paid from an open contract or
        with a cheque not cleared yet are left as they are. A deposit to an
        open contract chosen on the order is then added to it."""
        if not self.env.su and not self.env.user.has_group('bn_advance_donation.group_adv_don_manager'):
            raise AccessError(_("Only Advance Donation managers can sync the Donor A/c receipts."))
        products = self.env['product.product']._bn_donor_account_products()
        orders = self.sudo() if self else self.sudo().search([
            ('lines.product_id', 'in', products.ids), ('state', 'in', PAID_STATES)])
        orders = orders.filtered(lambda o: o.state in PAID_STATES and not o.bn_programs_undone)
        Receipt = self.env['advance.donation.receipt'].sudo()
        linked = orders._bn_linked_advance_donation_receipts()
        created = Receipt
        skipped = defaultdict(list)
        for order in orders:
            lines = order._bn_donor_account_amounts()
            if not lines:
                continue
            reference = order.pos_reference or order.name
            if linked[order.id]:
                skipped[_('already has its receipt')].append(reference)
                continue
            vals, why = order._bn_donor_account_receipt_vals()
            if not vals:
                skipped[why].append(reference)
                continue
            try:
                with self.env.cr.savepoint():
                    receipts = Receipt.create([dict(
                        vals, amount=amount, product_id=line.product_id.id, donor_id=order.partner_id.id,
                        pos_order_id=order.id, pos_session_id=order.session_id.id,
                        pos_reference=order.pos_reference, state='paid',
                        remarks=_('Synced from POS Order %s') % order.name) for line, amount in lines])
            except Exception as error:  # one order that fails does not stop the others
                _logger.exception("Donor A/c receipt sync: POS order %s failed", order.name)
                skipped[_('failed (%s)') % error].append(reference)
                continue
            created |= receipts
        created.pos_order_id._bn_oc_deposit_apply()
        _logger.info("Donor A/c receipt sync: %s receipt(s) for %s order(s); skipped: %s",
                     len(created), len(created.pos_order_id), {why: len(refs) for why, refs in skipped.items()})

        message = _('%(receipts)s receipt(s) made for %(orders)s order(s).',
                    receipts=len(created), orders=len(created.pos_order_id))
        if skipped:
            message += ' ' + _('Skipped: %s.') % '; '.join(
                '%s: %s (%s)' % (why, len(refs), ', '.join(refs[:10]) + (', ...' if len(refs) > 10 else ''))
                for why, refs in skipped.items())
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Donor A/c receipts'),
                'message': message,
                'type': 'success' if created else 'warning',
                'sticky': True,
                'next': {
                    'type': 'ir.actions.act_window',
                    'name': _('Synced Receipts'),
                    'res_model': 'advance.donation.receipt',
                    'view_mode': 'tree,form',
                    'views': [(False, 'tree'), (False, 'form')],
                    'domain': [('id', 'in', created.ids)],
                } if created else {'type': 'ir.actions.act_window_close'},
            },
        }

    # ------------------------------------------------------------------
    # Refund of an order settled against an open contract
    # ------------------------------------------------------------------
    def action_pos_order_paid(self):
        for refund in self.filtered(lambda o: o.refunded_order_ids and o.state not in ('paid', 'done', 'invoiced')):
            refund._bn_oc_check_refund_payment()
        return super().action_pos_order_paid()

    def _bn_oc_check_refund_payment(self):
        """A refund gives back with the Advance Donation payment method
        exactly what the contract paid for the orders it undoes: that amount
        goes back to the contract, not to the donor's hand."""
        self.ensure_one()
        currency = self.currency_id
        given_back = -self._bn_oc_amount()
        originals = self.refunded_order_ids.sudo().filtered(lambda o: o.advance_donation_id)
        if not originals and currency.is_zero(given_back):
            return
        undone = self._bn_refund_program_orders() & originals if originals else originals
        expected = sum(order._bn_oc_amount() for order in undone)
        if currency.compare_amounts(given_back, expected):
            contracts = undone.advance_donation_id or originals.advance_donation_id
            raise UserError(_(
                'Refund %(refund)s must give back %(expected)s with the Advance Donation payment method (it '
                'returns to the open contract %(contracts)s), and the rest with the method the customer paid '
                'with. It gives back %(given)s with Advance Donation.',
                refund=self.name, expected=expected, given=given_back,
                contracts=', '.join(contracts.mapped('name')) or '-'))

    def _bn_oc_reverse(self, reason):
        """The order's Advance Donation payment was given back: its contract
        lines (and disbursement lines) are removed, so what they used returns
        to the contract's balance (or credit). A closed contract is reopened
        by a manager first."""
        if self.env.context.get('bn_after_bounce'):
            # a bounced cheque given back: the contract's part of the order stays paid
            return
        Line = self.env['advance.donation.lines'].sudo()
        lines = Line.search([('pos_order_id', 'in', self.ids)])
        if not lines:
            return
        closed = lines.advance_donation_id.filtered('is_closed')
        if closed:
            raise UserError(_(
                'The open contract %s is closed: an Advance Donation manager reopens it before this order can '
                'be taken back.', ', '.join(closed.mapped('name'))))
        Disbursement = self.env['advance.donation.disbursement.line'].sudo()
        for order in self.sudo():
            order_lines = lines.filtered(lambda l: l.pos_order_id == order)
            if not order_lines:
                continue
            contract = order_lines.advance_donation_id
            self.env.cr.execute('SELECT id FROM advance_donation WHERE id IN %s FOR UPDATE', [tuple(contract.ids)])
            amount = sum(order_lines.mapped('amount'))
            credit = sum(order_lines.mapped('remaining_amount'))
            Disbursement.search([('pos_order_id', '=', order.id)]).unlink()
            order_lines.unlink()
            contract.invalidate_recordset()
            # what the lines used is free again: first for the lines still on credit
            contract._oc_settle_credit()
            contract.message_post(body=_(
                'POS order %(order)s was taken back (%(reason)s): its lines (%(amount)s, of which %(credit)s '
                'on credit) were removed and the amount returned to the contract.',
                order=order.pos_reference or order.name, reason=reason, amount=amount, credit=credit))

    def _bn_reverse_programs(self, reason):
        """Its payment taken back: what it settled on an open contract is
        removed again, and the cash advance donation receipts it made are
        cancelled, while no advance donation uses them."""
        res = super()._bn_reverse_programs(reason)
        self._bn_oc_reverse(reason)
        Receipt = self.env['advance.donation.receipt'].sudo()
        receipts = Receipt.search([('pos_order_id', 'in', self.ids), ('payment_type', '=', 'cash'),
                                   ('state', '=', 'paid')])
        if not receipts:
            return res
        # a deposit to an open contract leaves it again, while the contract has not used the money
        for order in self.sudo().filtered('advance_donation_deposit_id'):
            order.advance_donation_deposit_id._oc_pos_deposit_release(
                receipts.filtered(lambda r: r.pos_order_id == order), reason)
        usages = self.env['advance.donation.slip.usage'].sudo().search([('donation_slip_id', 'in', receipts.ids)])
        used = receipts.filtered(lambda r: r.donation_id or r in usages.donation_slip_id) | \
            self.env['advance.donation'].sudo().search([('donation_slip_ids', 'in', receipts.ids)]).donation_slip_ids & receipts
        if used:
            raise UserError(_(
                'The payment cannot be taken back: its advance donation receipts %s are already used by an '
                'advance donation. Release them there first.', ', '.join(used.mapped('name'))))
        receipts.write({'state': 'cancel'})
        for receipt in receipts:
            receipt.message_post(body=_('Cancelled: its POS order was taken back (%s).') % reason)
        return res

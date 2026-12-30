from odoo import models


# pos.session._is_restricted_product() result -> slip type used on the closing screen
SLIP_TYPES = {1: 'restricted', 2: 'unrestricted', 0: 'neutral'}


class POSSession(models.Model):
    _inherit = 'pos.session'


    def _validate_session(self, balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None, lines=None):
        res = super()._validate_session(balancing_account, amount_to_balance, bank_payment_method_diffs, lines)

        # anything but True means the session was not closed (unbalanced entry)
        if res is True and lines:
            self._set_cheque_deposit_bank(lines)
            self._mark_cheque_slip_lines(lines)

        return res

    def _mark_cheque_slip_lines(self, lines):
        """The deposit slip items of the closing entry that are cheques (each
        cheque's own line on the closing screen): the cheque's Clear moves
        them to the bank, so Journal Transfer leaves them out."""
        self.ensure_one()
        currency = self.currency_id
        items = self.sudo().move_id.line_ids.filtered(
            lambda l: l.pos_deposit_session_id == self and not l.pos_cheque_id)
        for vals in (lines or {}).values():
            for entries in (vals or {}).values():
                for entry in entries or []:
                    cheque_id, ref = entry.get('pos_cheque_id'), entry.get('ref') or ''
                    amount = entry.get('amount') or 0.0
                    if not cheque_id or currency.is_zero(amount):
                        continue
                    bank = entry.get('bank')
                    bank_id = int(bank) if bank and str(bank) != '0' else False
                    item = items.filtered(lambda l: not l.pos_cheque_id and l.bank_journal_id.id == bank_id
                                          and not currency.compare_amounts(l.balance, amount)
                                          and (l.name or '').endswith(' - %s' % ref))[:1]
                    if item:
                        item.pos_cheque_id = int(cheque_id)

    def _after_closing_entry_posted(self):
        """Cheques cleared while the session's entry was still a draft: their
        deposit is matched with it now."""
        super()._after_closing_entry_posted()
        cheques = self.env['pos.cheque'].sudo().search([
            ('pos_order_id.session_id', 'in', self.ids), ('state', '=', 'clear'), ('move_id', '!=', False)])
        for cheque in cheques:
            order = cheque._get_pos_order()
            if order:
                cheque._reconcile_clearing(order, cheque._get_clearing_account(order, cheque._cheque_payment(order)))

    def get_auto_slip_lines(self):
        """One deposit slip line per cheque taken in the session, with its
        number and amount (split by category as the totals are): the cashier
        only chooses the bank each cheque is deposited to. A cancelled cheque
        has none: its refund in the session nets it to nothing."""
        lines = super().get_auto_slip_lines()
        currency = self.currency_id
        company = self.company_id
        labels = {'restricted': company.restricted_category, 'unrestricted': company.unrestricted_category,
                  'neutral': 'Non-Donation'}
        Slip = self.env['pos.session.slip']
        slip_methods = self._slip_methods()
        orders = self._get_closed_orders().sudo()
        # read as superuser: POS users have no rights on pos.cheque. A cheque
        # return ("Settle Order") names the order it gives back.
        by_id = {order.id: order for order in orders}
        cheque_of = {}
        # a bounced cheque given back in a later session: its return pays it
        # back by the cheque, and makes its (negative) line here
        later = {}
        for order in orders:
            given_back = by_id.get(order.pos_cheque_order_id) if order.pos_cheque_order_id else None
            if order.pos_cheque_order_id and not given_back:
                taken = order.browse(order.pos_cheque_order_id).exists()
                if taken.pos_cheque_id:
                    later[order.id] = taken.pos_cheque_id
            cheque = order.pos_cheque_id or (given_back.pos_cheque_id if given_back else False) or later.get(order.id)
            if cheque:
                cheque_of[order.id] = cheque
        payments = orders.payment_ids.filtered(
            lambda p: p.payment_method_id in slip_methods and p.pos_order_id.id in cheque_of)
        # a cheque cancelled or given back in this session (its order and its
        # refund / return both name it): it nets to nothing, nothing of it
        # goes to the bank
        netted = {}
        for payment in payments:
            key = (cheque_of[payment.pos_order_id.id], payment.payment_method_id)
            netted[key] = netted.get(key, 0.0) + payment.amount
        # only the order that took the cheque makes its deposit line, not
        # the refund / return that gives it back
        def took_it(order):
            given_back = by_id.get(order.pos_cheque_order_id) if order.pos_cheque_order_id else None
            return (order.pos_cheque_id and not (given_back and given_back.pos_cheque_id == order.pos_cheque_id)) \
                or order.id in later
        payments = payments.filtered(lambda p: took_it(p.pos_order_id) and not currency.is_zero(
            netted[(cheque_of[p.pos_order_id.id], p.payment_method_id)]))
        for payment in payments:
            cheque = cheque_of[payment.pos_order_id.id]
            for slip_type, amount in self._payment_split(payment).items():
                if currency.is_zero(amount):
                    continue
                slip = Slip.create({
                    'session_id': self.id,
                    'pos_payment_method_id': payment.payment_method_id.id,
                    'type': labels[slip_type],
                    'slip_no': cheque.name,
                    'amount': amount,
                    'pos_cheque_id': cheque.id,
                })
                lines.append({
                    'payment_method_id': payment.payment_method_id.id,
                    'type': slip_type,
                    'amount': amount,
                    'ref': cheque.name,
                    'record_id': slip.id,
                    'pos_cheque_id': cheque.id,
                    'cheque_bank': cheque.bank_name or '',
                })
        return lines

    def _set_cheque_deposit_bank(self, lines):
        """Copy the bank selected on the closing screen to the cheques of this
        session (Treasury > POS Cheque > Deposit to Bank). A cleared cheque
        keeps its bank, same as on the list where it is readonly by then."""
        self.ensure_one()
        slips = {int(pm_id): vals or {} for pm_id, vals in lines.items()}
        # the bank chosen on each cheque's own line(s)
        cheque_banks = {}
        for vals in slips.values():
            for entries in vals.values():
                for entry in entries or []:
                    bank = entry.get('bank')
                    if entry.get('pos_cheque_id') and bank and str(bank) != '0':
                        cheque_banks.setdefault(int(entry['pos_cheque_id']), int(bank))

        for order in self.order_ids.filtered(lambda o: o.pos_cheque_id.state in ('draft', 'bounce')):
            bank_id = cheque_banks.get(order.pos_cheque_id.id) or self._get_cheque_deposit_bank(order, slips)
            if bank_id:
                order.pos_cheque_id.bank_id = bank_id

    def _get_cheque_deposit_bank(self, order, slips):
        """Bank of the slip the order falls under: its payment method and its
        restricted / unrestricted / non-donation type."""
        amounts = {}
        for line in order.lines:
            slip_type = SLIP_TYPES[self._is_restricted_product(line.product_id)]
            amounts[slip_type] = amounts.get(slip_type, 0.0) + line.price_subtotal_incl

        # an order mixing types is one cheque all the same: biggest part wins
        for payment in order.payment_ids.sorted('amount', reverse=True):
            pm_slips = slips.get(payment.payment_method_id.id) or {}
            for slip_type in sorted(amounts, key=amounts.get, reverse=True):
                for slip in pm_slips.get(slip_type) or []:
                    bank = slip.get('bank')
                    if bank and str(bank) != '0':
                        return int(bank)

        return False

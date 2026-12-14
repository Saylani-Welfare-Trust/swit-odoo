import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class PosOrder(models.Model):
    _inherit = 'pos.order'

    # Outstanding microfinance balance after an installment paid in POS, shown on the receipt
    has_microfinance_remaining = fields.Boolean(copy=False)
    microfinance_remaining_amount = fields.Float(string='Microfinance Remaining Amount', copy=False)

    @api.model
    def _pos_process_products(self):
        """Installment and security deposit: added by the Microfinance POS Actions."""
        res = super()._pos_process_products()
        res['microfinance_intallement_product'] = ('microfinance',)
        res['microfinance_security_depsoit_product'] = ('microfinance',)
        return res

    @api.model
    def _bn_program_audit_sources(self):
        products = self._bn_mf_products()
        return super()._bn_program_audit_sources() + [(_('Microfinance'), 'microfinance', lambda loan: products)]

    @api.model
    def _order_fields(self, ui_order):
        vals = super()._order_fields(ui_order)
        microfinance_data = (ui_order.get('extra_data') or {}).get('microfinance') or {}
        if microfinance_data.get('remaining_amount') is not None:
            vals['has_microfinance_remaining'] = True
            vals['microfinance_remaining_amount'] = microfinance_data['remaining_amount']
        return vals

    # ------------------------------------------------------------------
    # Security deposit, installment and recovery paid at the POS: applied to
    # the loan by the server when it receives the paid order, online or sent
    # later from offline. Once per order (the slip carries the order).
    # ------------------------------------------------------------------
    @api.model
    def _process_order(self, order, draft, existing_order):
        order_id = super()._process_order(order, draft, existing_order)
        mf_data = ((order.get('data') or {}).get('extra_data') or {}).get('microfinance')
        pos_order = self.browse(order_id)
        if mf_data and not draft and pos_order.state in ('paid', 'done', 'invoiced'):
            try:
                with self.env.cr.savepoint():
                    pos_order.sudo()._bn_mf_apply(mf_data)
            except Exception:
                # the money is taken: the order is kept, the loan is told
                _logger.exception("POS order %s: microfinance payment not applied", pos_order.name)
                loan = self.env['microfinance'].sudo().browse(mf_data.get('microfinance_id') or []).exists()
                if loan:
                    loan.message_post(body=_(
                        'POS order %(order)s (%(amount)s) was paid for this loan but could not be '
                        'applied to it. Apply it by hand.', order=pos_order.name, amount=pos_order.amount_total))
        return order_id

    def _bn_mf_products(self):
        """The Microfinance products (installment, security deposit) of the order's company."""
        return self._bn_setting_products('microfinance_intallement_product', 'microfinance_security_depsoit_product')

    def _bn_mf_paid(self):
        """What the order pays for its loan: its Microfinance lines."""
        return sum(self._bn_program_lines('microfinance', self._bn_mf_products()).mapped('price_subtotal_incl'))

    def _bn_mf_payment_values(self):
        cheque = self.pos_cheque_id
        return {
            'payment_method': 'cheque' if (cheque or self.cheque_number) else 'cash',
            'bank_name': self.bank_name or False,
            'cheque_no': self.cheque_number or False,
            'cheque_date': self.cheque_date or False,
            'donee_id': self.partner_id.id or False,
            'state': 'paid',
            'date': fields.Date.context_today(self),
            'pos_reference': self.pos_reference,
            'pos_session_id': self.session_id.id,
        }

    def _bn_mf_apply(self, mf_data):
        self.ensure_one()
        loan = self.env['microfinance'].browse(mf_data.get('microfinance_id') or []).exists()
        if not loan and mf_data.get('record_number'):
            loan = loan.search(['|', ('name', '=', mf_data['record_number']),
                                ('old_system_record', '=', mf_data['record_number'])], limit=1)
        if not loan:
            raise ValueError('loan %s not found' % mf_data.get('record_number'))
        products = self._bn_mf_products()
        if mf_data.get('security_desposit'):
            # the deposit asked for, exactly
            deposit = loan._bn_pos_security_deposit()
            expected = deposit.amount if deposit and deposit.state != 'paid' else loan.security_deposit
            if self._bn_program_check(loan, 'microfinance', expected, products, _('Security Deposit')):
                self._bn_mf_apply_security_deposit(loan)
            return
        # installments and recovery: any amount, settled oldest first
        if not self._bn_program_check(loan, 'microfinance', None, products, _('Microfinance')):
            return
        if mf_data.get('microfinance_line_ids'):
            return self._bn_mf_apply_installment(loan)
        return self._bn_mf_apply_recovery(loan)

    def _bn_mf_already(self, loan, payment_type):
        return self.env['microfinance.installment'].search_count([
            ('microfinance_id', '=', loan.id), ('payment_type', '=', payment_type),
            ('pos_reference', '=', self.pos_reference)])

    def _bn_mf_apply_security_deposit(self, loan):
        if self._bn_mf_already(loan, 'security'):
            return
        amount = self._bn_mf_paid()
        values = dict(self._bn_mf_payment_values(), amount=amount)
        deposit = loan._bn_pos_security_deposit()
        if deposit and deposit.state != 'paid':
            deposit.write(values)
        else:
            if deposit:
                # paid already (e.g. twice while offline): the money is kept on its own slip
                loan.message_post(body=_(
                    'Security Deposit received again with POS order %(order)s (%(amount)s): it was already '
                    'paid with %(slip)s. Refund or adjust one of them.',
                    order=self.name, amount=amount, slip=deposit.name))
            deposit = self.env['microfinance.installment'].create(dict(
                values, payment_type='security', microfinance_id=loan.id))
        if not loan.sd_slip_id or loan.sd_slip_id.state != 'paid':
            # the loan's SD slip: Move to Treasury / Proceed need it
            loan.sd_slip_id = deposit

    def _bn_mf_apply_installment(self, loan):
        """The amount paid goes to the unpaid installments, oldest due first."""
        if self._bn_mf_already(loan, 'installment'):
            return
        paid = self._bn_mf_paid()
        left = self._bn_mf_settle(loan.microfinance_line_ids, paid)
        self.env['microfinance.installment'].create(dict(
            self._bn_mf_payment_values(), payment_type='installment', microfinance_id=loan.id, amount=paid))
        if left > 0:
            loan.message_post(body=_(
                'POS order %(order)s paid %(extra)s more than the installments still due.',
                order=self.name, extra=left))
        self.write({
            'has_microfinance_remaining': True,
            'microfinance_remaining_amount': sum(loan.microfinance_line_ids.mapped('remaining_amount')),
        })

    def _bn_reverse_programs(self, reason):
        """Its cheque cancelled before deposit: the security deposit slip is
        cancelled, and what was paid on the installments / recovery is taken
        off them again (the PDC cheque goes back to Draft)."""
        res = super()._bn_reverse_programs(reason)
        for order in self.sudo():
            if order._bn_mf_paid():
                order._bn_mf_reverse(reason)
        return res

    def _bn_mf_reverse(self, reason):
        self.ensure_one()
        slips = self.env['microfinance.installment']
        if self.pos_reference:
            slips = slips.search([('pos_reference', '=', self.pos_reference), ('state', '=', 'paid'),
                                  ('pos_session_id', '=', self.session_id.id)])
        loans = slips.microfinance_id
        for slip in slips:
            if slip.payment_type == 'installment':
                self._bn_mf_unsettle(slip.microfinance_id.microfinance_line_ids, slip.amount)
        slips.write({'state': 'cancel'})
        if not slips and self.source_document:
            # a recovery: no slip, the recovery installments were paid
            loans = self.env['microfinance'].search([('name', '=', self.source_document)], limit=1)
            if loans:
                self._bn_mf_unsettle(loans.microfinance_recovery_line_ids, self._bn_mf_paid())
        cheque = self.pos_cheque_id
        pdc_line = cheque and cheque._get_microfinance_pdc_line()
        if pdc_line:
            pdc_line.state_cheque = 'draft'
        for loan in loans:
            loan.message_post(body=_(
                'POS order %(order)s (%(amount)s) was refunded: its cheque %(cheque)s was cancelled before '
                'deposit (%(reason)s). What it paid on this loan was taken off again.',
                order=self.name, amount=self._bn_mf_paid(), cheque=cheque.name or '-', reason=reason))

    @api.model
    def _bn_mf_unsettle(self, lines, amount):
        """Take ``amount`` off the paid ``lines``, latest due first: the
        reverse of _bn_mf_settle, so the lines end as if it was never paid."""
        left = amount
        today = fields.Date.today()
        for line in lines.filtered(lambda l: l.paid_amount > 0).sorted(
                lambda l: (l.due_date or today, l.id), reverse=True):
            if left <= 0:
                break
            part = min(line.paid_amount, left)
            left -= part
            paid = line.paid_amount - part
            vals = {'paid_amount': paid, 'state': 'partial' if paid > 0 else 'unpaid'}
            if not paid and 'payment_date' in line._fields:
                vals['payment_date'] = False
            if 'paid_date' in line._fields:
                vals['paid_date'] = False
            line.write(vals)
        return left

    @api.model
    def _bn_mf_settle(self, lines, amount):
        """``amount`` paid on the unpaid ``lines``, oldest due first: each
        is paid or partly paid. Returns what is left over."""
        left = amount
        today = fields.Date.today()
        for line in lines.filtered(lambda l: l.state != 'paid').sorted(lambda l: (l.due_date or today, l.id)):
            if left <= 0:
                break
            due = line.amount - line.paid_amount
            if due <= 0:
                continue
            part = min(due, left)
            left -= part
            line.write({
                'paid_amount': line.paid_amount + part,
                'state': 'paid' if part >= due else 'partial',
            })
        return left

    def _bn_mf_apply_recovery(self, loan):
        """The amount paid goes to the unpaid recovery installments, oldest due first."""
        left = self._bn_mf_settle(loan.microfinance_recovery_line_ids, self._bn_mf_paid())
        if left > 0:
            loan.message_post(body=_(
                'POS order %(order)s paid %(extra)s more than the recovery installments still due.',
                order=self.name, extra=left))

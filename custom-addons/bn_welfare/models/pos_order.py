import logging

from odoo import _, api, models

_logger = logging.getLogger(__name__)


def _line_ids(lines):
    return [line.get('id') for line in lines or [] if isinstance(line, dict) and line.get('id')]


def _amount(lines):
    """What the POS puts on the order for welfare ``lines``: a one-time line
    its total (less its advance donation), a recurring line its amount."""
    return sum(lines.mapped('total_amount' if lines._name == 'welfare.line' else 'amount'))


class PosOrder(models.Model):
    _inherit = 'pos.order'

    @api.model
    def _pos_process_products(self):
        """Welfare disbursement / return: added by the Welfare POS Actions."""
        res = super()._pos_process_products()
        res['welfare_product'] = ('welfare', 'welfare_return')
        return res

    @api.model
    def _bn_program_audit_sources(self):
        product = self._bn_wf_product()
        return super()._bn_program_audit_sources() + [(
            _('Welfare'), 'welfare',
            lambda request: product | request.welfare_line_ids.product_id | request.welfare_recurring_line_ids.product_id)]

    def _pos_documents(self, extra_data):
        res = super()._pos_documents(extra_data)
        Line, Recurring = self.env['welfare.line'], self.env['welfare.recurring.line']
        wf = extra_data.get('welfare') or {}
        ids = _line_ids(wf.get('recurring_line_ids') if wf.get('is_recurring') else wf.get('welfare_line_ids'))
        res.append((Recurring if wf.get('is_recurring') else Line).browse(ids).exists())
        ret = extra_data.get('welfare_return') or {}
        res.append((Recurring if ret.get('return_type') == 'recurring' else Line).browse(_line_ids(ret.get('line_ids'))).exists())
        return res

    @api.model
    def _process_order(self, order, draft, existing_order):
        """The welfare lines paid out / taken back with the order: applied
        when the server receives the paid order, also for an order saved
        offline and sent later (create_from_ui skips an order sent twice)."""
        order_id = super()._process_order(order, draft, existing_order)
        extra = (order.get('data') or {}).get('extra_data') or {}
        wf, ret = extra.get('welfare'), extra.get('welfare_return')
        if not (wf or ret) or draft:
            return order_id
        pos_order = self.browse(order_id)
        if pos_order.state not in ('paid', 'done', 'invoiced'):
            return order_id
        for key, data, apply in (('welfare', wf, '_bn_wf_apply_payment'), ('welfare_return', ret, '_bn_wf_apply_return')):
            if not data:
                continue
            try:
                with self.env.cr.savepoint():
                    getattr(pos_order.sudo(), apply)(data)
            except Exception:
                # the money moved (also offline): the order is kept, the request is told
                _logger.exception("POS order %s: %s not applied", pos_order.name, key)
                request = pos_order._bn_wf_request(data)
                if request:
                    request.message_post(body=_(
                        'POS order %(order)s (%(amount)s) was paid for this request but could not be '
                        'applied to it. Apply it by hand.', order=pos_order.name, amount=pos_order.amount_total))
        return order_id

    def _bn_wf_request(self, data):
        Welfare = self.env['welfare'].sudo()
        request = Welfare.browse(data.get('welfare_id') or []).exists()
        number = data.get('record_number')
        if not request and number:
            request = Welfare.search(['|', ('name', '=', number), ('old_system_id', '=', number)], limit=1)
        return request

    def _bn_wf_product(self):
        return self._bn_setting_products('welfare_product')

    def _bn_wf_apply_payment(self, wf):
        """Disbursement: the lines are paid (collected for Marfat), the HOD
        lines the cashier deleted are cancelled."""
        if wf.get('is_welfare_order') is not True:
            return
        Model = self.env['welfare.recurring.line' if wf.get('is_recurring') else 'welfare.line']
        lines = Model.browse(_line_ids(wf.get('recurring_line_ids') if wf.get('is_recurring') else wf.get('welfare_line_ids'))).exists()
        if not lines:
            raise ValueError('welfare %s: no lines to pay' % wf.get('record_number'))
        # paid out on the order: the lines' amounts, as money out
        if not self._bn_program_check(lines.welfare_id[:1], 'welfare', -_amount(lines),
                                      self._bn_wf_product(), _('Welfare')):
            return
        paid = lines.filtered(lambda l: l.state not in ('draft', 'delivered'))
        lines -= paid
        if lines:
            lines.action_disbursed()
        if paid:
            # paid already (e.g. twice while offline): the money is on this order
            for request in paid.welfare_id:
                request.message_post(body=_(
                    'POS order %(order)s (%(amount)s) paid lines of this request that were already paid: '
                    '%(lines)s. Take the money back or adjust.', order=self.name, amount=self.amount_total,
                    lines=', '.join(paid.filtered(lambda l: l.welfare_id == request).product_id.mapped('display_name'))))
        removed = wf.get('removed_hod_line_ids') or []
        if removed and not wf.get('is_recurring'):
            self.env['welfare.line'].browse([i for i in removed if isinstance(i, int)]).action_cancel_from_pos()

    def _bn_wf_apply_return(self, ret):
        """Return: the Marfat lines taken back at the counter."""
        Model = self.env['welfare.recurring.line' if ret.get('return_type') == 'recurring' else 'welfare.line']
        lines = Model.browse(_line_ids(ret.get('line_ids'))).exists()
        if not lines:
            raise ValueError('welfare %s: no lines to take back' % ret.get('record_number'))
        # taken back on the order: the lines' amounts (each line its own product)
        if not self._bn_program_check(lines.welfare_id[:1], 'welfare_return', _amount(lines),
                                      lines.product_id | self._bn_wf_product(), _('Welfare Return')):
            return
        done = self.env[Model._name]
        for line in lines:
            if line.state == 'pending' and line.payment_type == 'assigned_officer':
                line.action_return_to_pos()
            else:
                done |= line
        for request in done.welfare_id:
            # returned already (e.g. twice while offline): the money is on this order
            request.message_post(body=_(
                'POS order %(order)s (%(amount)s) took back lines of this request that were not pending: '
                '%(lines)s. Refund or adjust.', order=self.name, amount=self.amount_total,
                lines=', '.join(done.filtered(lambda l: l.welfare_id == request).product_id.mapped('display_name'))))

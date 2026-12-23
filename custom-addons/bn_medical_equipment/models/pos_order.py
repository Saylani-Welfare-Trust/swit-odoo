import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class POSOrder(models.Model):
    _inherit = 'pos.order'

    @api.model
    def _pos_process_products(self):
        """Security deposit taken or returned by the Medical Equipment POS Actions."""
        res = super()._pos_process_products()
        res['medical_equipment_security_depsoit_product'] = ('medical_equipment',)
        return res

    @api.model
    def _bn_program_audit_sources(self):
        deposit = self._bn_me_deposit_product()
        return super()._bn_program_audit_sources() + [(
            _('Medical Equipment'), 'medical.equipment',
            lambda request: deposit | request.medical_equipment_line_ids.product_id)]

    @api.model
    def _process_order(self, order, draft, existing_order):
        """Medical equipment payments are applied once the order is saved
        (not from the POS before validation, which would update the request
        even when the order never reaches the server)."""
        order_id = super()._process_order(order, draft, existing_order)
        me_data = ((order.get('data') or {}).get('extra_data') or {}).get('medical_equipment')
        pos_order = self.browse(order_id)
        if me_data and not draft and pos_order.state in ('paid', 'done', 'invoiced'):
            try:
                with self.env.cr.savepoint():
                    pos_order.sudo()._apply_medical_equipment_payment(me_data)
            except Exception:
                # the money is taken (also offline): the order is kept, the request is told
                _logger.exception("POS order %s: medical equipment payment not applied", pos_order.name)
                equipment = self.env['medical.equipment'].sudo().browse(
                    me_data.get('equipment_id') or me_data.get('medical_equipment_id') or []).exists()
                if equipment:
                    equipment.message_post(body=_(
                        'POS order %(order)s (%(amount)s) was paid for this request but could not be '
                        'applied to it. Apply it by hand.', order=pos_order.name, amount=pos_order.amount_total))
        return order_id

    def _bn_me_deposit_product(self):
        return self._bn_setting_products('medical_equipment_security_depsoit_product')

    def _bn_me_settle_expected(self, equipment):
        """(amount expected, products of an untagged order, label) of settling
        ``equipment`` in its current state: the deposit back (refund), the
        remaining amount donated, or its equipment (their deposit, 0 for a 0% request)."""
        deposit = self._bn_me_deposit_product()
        if equipment.state == 'refund':
            return -equipment.total_amount, deposit, _('Security Deposit refund')
        if equipment.state == 'donate':
            return -equipment.remaining_amount, deposit, _('Donate')
        return equipment.total_amount, equipment.medical_equipment_line_ids.product_id, _('Medical Equipment')

    def _apply_medical_equipment_payment(self, me_data):
        self.ensure_one()
        Equipment = self.env['medical.equipment']

        # receiving popup: payment / refund of an equipment request
        if me_data.get('equipment_id'):
            equipment = Equipment.browse(me_data['equipment_id']).exists()
            if not equipment:
                raise ValueError('medical equipment request %s not found' % me_data.get('record_number'))
            if not self._bn_program_check(equipment, 'medical_equipment', *self._bn_me_settle_expected(equipment)):
                return
            if equipment.state == 'donate' and equipment.remaining_amount:
                equipment.remaining_amount = 0
            elif equipment.state == 'sd_received':
                equipment.state = 'payment_received'
            elif equipment.state == 'refund':
                equipment.state = 'payment_return'
            else:
                # settled already (e.g. twice while offline): the money is on this order
                equipment.message_post(body=_(
                    'POS order %(order)s (%(amount)s) settled this request again: it was already settled '
                    '(status %(state)s). Refund or adjust one of them.', order=self.name,
                    amount=self.amount_total, state=equipment.state))
            return

        # provisional popup: security deposit of an approved request
        equipment = Equipment.browse(me_data.get('medical_equipment_id') or []).exists()
        if not equipment and me_data.get('medical_equipment_request_no'):
            equipment = Equipment.search([('name', '=', me_data['medical_equipment_request_no'])], limit=1)
        if not equipment:
            raise ValueError('medical equipment request %s not found' % me_data.get('medical_equipment_request_no'))
        if not self._bn_program_check(equipment, 'medical_equipment', equipment.total_amount,
                                      self._bn_me_deposit_product(), _('Security Deposit')):
            return
        cheque = self.pos_cheque_id
        deposit = equipment._get_security_deposit()
        if cheque and deposit and cheque.medical_security_deposit_id == deposit and deposit.state == 'pending':
            return  # this order's cheque, already recorded
        if deposit.state in ('paid', 'pending'):
            # taken twice (e.g. while offline): the money is on this order
            equipment.message_post(body=_(
                'Security Deposit received again with POS order %(order)s (%(amount)s): it was already '
                'received with %(slip)s. Refund or adjust one of them.', order=self.name,
                amount=self.amount_total, slip=deposit.name))
            return
        if equipment.state not in ('cfo_approval', 'approved'):
            _logger.warning("POS order %s: security deposit of %s not recorded, request in status %s",
                            self.name, equipment.name, equipment.state)
            equipment.message_post(body=_(
                'POS order %(order)s (%(amount)s) took the Security Deposit, but the request was in status '
                '%(state)s: it was not recorded. Record it by hand or refund it.', order=self.name,
                amount=self.amount_total, state=equipment.state))
            return
        deposit = equipment._receive_security_deposit('pending' if cheque else 'paid', {
            'amount': equipment.total_amount,
            'payment_method': 'cheque' if cheque else 'cash',
            'bank_name': self.bank_name or False,
            'cheque_no': self.cheque_number or False,
            'cheque_date': self.cheque_date or False,
            'date': self.date_order.date() if self.date_order else fields.Date.today(),
            # the order that paid it: a refund of the order cancels the deposit
            'pos_order_id': self.id,
        })
        if cheque and not cheque.medical_security_deposit_id:
            cheque.medical_security_deposit_id = deposit

    def _bn_stock_elsewhere_lines(self):
        """The equipment settled at the POS is delivered by the Medical
        Equipment transfer made when its security deposit is received (_me_create_transfer),
        with its serial numbers, and done by the storekeeper: the POS order moves no stock for it. The
        order carries the request number as its source document."""
        lines = super()._bn_stock_elsewhere_lines()
        names = {name for name in self.mapped('source_document') if name}
        if not names:
            return lines
        requests = self.env['medical.equipment'].sudo().search([('name', 'in', list(names))])
        for order in self:
            request = requests.filtered(lambda r: r.name == order.source_document)[:1]
            if request:
                products = request.medical_equipment_line_ids.product_id
                lines |= order.lines.filtered(lambda l: l.product_id in products and l.qty > 0)
        return lines

    def _pos_documents(self, extra_data):
        res = super()._pos_documents(extra_data)
        me_id = (extra_data.get('medical_equipment') or {}).get('equipment_id')
        equipment = self.env['medical.equipment'].browse(me_id).exists() if me_id else self.env['medical.equipment']
        return res + [equipment, equipment.sd_slip_id]

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class POSSessionSlip(models.Model):
    _inherit = 'pos.session.slip'

    # made from this cheque on the closing screen (its number and amount)
    pos_cheque_id = fields.Many2one('pos.cheque', string='Cheque', readonly=True, index='btree_not_null',
                                    ondelete='set null')

    @api.constrains('slip_no', 'session_id')
    def _check_unique_slip_no(self):
        # the cheque lines carry the cheque number: two donors' cheques can
        # bear the same number, and one cheque can cover several categories
        return super(POSSessionSlip, self.filtered(lambda slip: not slip.pos_cheque_id))._check_unique_slip_no()

    def _check_closing_edit(self, vals):
        """A cheque's slip has the cheque's number and amount, as on the
        closing screen: only its bank is chosen, and not once the cheque
        is cleared to its bank."""
        super()._check_closing_edit(vals)
        for slip in self.filtered(lambda s: s.pos_cheque_id and s.session_id.state == 'closed'):
            cheque = slip.sudo().pos_cheque_id
            if 'slip_no' in vals and slip._differs('slip_no', vals['slip_no']) or \
                    'amount' in vals and slip.currency_id.compare_amounts(slip.amount, vals['amount'] or 0.0):
                raise UserError(_(
                    "The number and amount of the slip of cheque %s are the cheque's: they cannot be changed.",
                    cheque.name))
            if 'bank_id' in vals and slip._differs('bank_id', vals['bank_id']) and cheque.state == 'clear':
                raise UserError(_(
                    "Cheque %(cheque)s is already cleared to %(bank)s: the bank of its slip cannot be changed.",
                    cheque=cheque.name, bank=cheque.bank_id.name))

    def _check_added_slip(self):
        # a cheque's slips are made from the cheque at closing
        for slip in self.filtered('pos_cheque_id'):
            raise UserError(_("The slips of cheque %s are made at closing: a cheque slip cannot be added.",
                              slip.sudo().pos_cheque_id.name))
        return super()._check_added_slip()

    def _check_can_remove(self):
        if self.pos_cheque_id and self.session_id.state == 'closed':
            raise UserError(_("The slip of cheque %s is the cheque's: it cannot be removed.",
                              self.sudo().pos_cheque_id.name))
        return super()._check_can_remove()

    def _sync_deposit_items(self, added=None, removed_items=None):
        # the cheque is deposited to the bank of its slip (as the closing
        # sets it: Treasury > POS Cheque > Deposit to Bank)
        items = super()._sync_deposit_items(added=added, removed_items=removed_items)
        for slip in self.sudo().filtered(lambda s: s.pos_cheque_id and s.bank_id):
            if slip.pos_cheque_id.state in ('draft', 'bounce') and slip.pos_cheque_id.bank_id != slip.bank_id:
                slip.pos_cheque_id.bank_id = slip.bank_id
        return items

from odoo import api, fields, models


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

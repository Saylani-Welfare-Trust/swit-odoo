from odoo import _, fields, models


class PosChequeCancelWizard(models.TransientModel):
    """Cancel a cheque still in the till: its order is refunded in its own
    session (pos.cheque.action_cancel_pending)."""
    _name = 'pos.cheque.cancel.wizard'
    _description = 'Cancel POS Cheque'

    cheque_id = fields.Many2one('pos.cheque', string='Cheque', required=True, readonly=True, ondelete='cascade')
    order_id = fields.Many2one('pos.order', string='Order', related='cheque_id.pos_order_id')
    session_id = fields.Many2one('pos.session', string='Session', related='cheque_id.pos_order_id.session_id')
    amount = fields.Float(related='cheque_id.amount')
    reason = fields.Text('Reason', required=True)

    def action_confirm(self):
        self.ensure_one()
        refund = self.cheque_id.action_cancel_pending(self.reason)
        if not self.env['pos.order'].check_access_rights('read', raise_exception=False):
            return {'type': 'ir.actions.act_window_close'}
        return {
            'type': 'ir.actions.act_window',
            'name': _('Refund'),
            'res_model': 'pos.order',
            'view_mode': 'form',
            'res_id': refund[:1].id,
            'target': 'current',
        }

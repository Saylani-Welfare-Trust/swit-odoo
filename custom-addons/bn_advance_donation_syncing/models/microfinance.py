from odoo import _, models, fields
from odoo.exceptions import UserError
import logging

_logger = logging.getLogger(__name__)


class MicrofinanceProductLineSync(models.Model):
    """Each product of an application can be funded by a donor's advance
    donation for that product (the solar plates by one donor, the battery by
    another)."""
    _inherit = 'microfinance.product.line'

    advance_donation_line_id = fields.Many2one('advance.donation.lines', string='Advance Donation Line',
                                               ondelete='set null', readonly=True, copy=False)

    def action_select_advance_donation(self):
        self.ensure_one()
        self.env['microfinance.product.line']._check_editable(self.microfinance_id) \
            if self.state in ('draft', 'hod_approve') else None
        return {
            'name': _('Select Advance Donation'),
            'type': 'ir.actions.act_window',
            'res_model': 'advance.donation.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_welfare_line_id': False,
                'default_recurring_line_id': False,
                'default_microfinance_product_line_id': self.id,
                'default_product_id': self.product_id.id,
            },
        }

    def action_remove_advance_donation(self):
        """The donation no longer funds this product: its reservation is released."""
        for line in self:
            if line.state not in ('draft', 'hod_approve', 'mem_approve'):
                raise UserError(_('The advance donation of %s can only be removed before approval.')
                                % line.microfinance_id.display_name)
            line._release_advance_donation(_('removed'))
        return True

    def _release_advance_donation(self, why):
        for line in self.filtered('advance_donation_id'):
            donation, amount = line.advance_donation_id, line.advance_donation_amount
            if line.advance_donation_line_id:
                line.advance_donation_line_id.sudo()._release_reservation(amount)
            line.write({'advance_donation_id': False, 'advance_donation_line_id': False,
                        'advance_donation_amount': 0.0})
            line.microfinance_id.message_post(body=_(
                'Advance donation %(donation)s (%(amount)s) %(why)s for %(product)s: its reservation is released.') % {
                'donation': donation.display_name, 'amount': amount, 'why': why,
                'product': line.product_id.display_name})


class MicrofinanceSync(models.Model):
    _inherit = 'microfinance'

    def action_reject(self):
        res = super().action_reject()
        # a rejected application gives its donors' money back to their donations
        self.filtered(lambda r: r.state == 'reject').product_line_ids._release_advance_donation(_('released (rejected)'))
        return res

    def _register_advance_disbursements(self):
        """The products were handed over (or the cash loan disbursed): each
        donor's donation is recorded as disbursed for its product."""
        for rec in self:
            for line in rec.product_line_ids.filtered(
                    lambda l: l.advance_donation_line_id and l.advance_donation_amount):
                donation_line = line.advance_donation_line_id.sudo()
                if self.env['advance.donation.disbursement.line'].sudo().search_count(
                        [('advance_donation_line_id', '=', donation_line.id), ('microfinance_id', '=', rec.id)]):
                    continue  # recorded once
                disbursement = donation_line._register_disbursement(
                    line.advance_donation_amount, line.subtotal, record_name=rec.name)
                disbursement.write({'microfinance_id': rec.id})

    def _complete_application(self):
        res = super()._complete_application()
        self.filtered(lambda r: r.state == 'done' and not r.in_recovery)._register_advance_disbursements()
        return res

    def action_move_to_done(self):
        res = super().action_move_to_done()
        self.filtered(lambda r: r.state == 'done' and not r.in_recovery)._register_advance_disbursements()
        return res

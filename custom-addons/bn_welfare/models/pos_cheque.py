from odoo import _, fields, models
from odoo.exceptions import UserError


class POSCheque(models.Model):
    _inherit = 'pos.cheque'

    source_model = fields.Selection(selection_add=[('welfare', 'Welfare')])
    welfare_line_ids = fields.Many2many(
        'welfare.line',
        'pos_cheque_welfare_line_rel_v2',
        'pos_cheque_id',
        'welfare_line_id',
        string="Welfare Lines",
    )
    welfare_recurring_line_ids = fields.Many2many(
        'welfare.recurring.line',
        'pos_cheque_welfare_recurring_line_rel_v2',
        'pos_cheque_id',
        'welfare_recurring_line_id',
        string='Welfare Recurring Lines',
    )

    def _clear_welfare(self):
        self.ensure_one()
        # call the real action, not a raw write — this also handles
        # advance_donation_line_id disbursement creation and calls
        # welfare_id._auto_disburse_if_all_lines_delivered() internally
        # Clearing is a cheque step (cheque rights checked by the caller); the
        # welfare lines are only writable by Welfare roles, so it runs as superuser.
        payable_lines = self.welfare_line_ids.sudo().filtered(lambda l: l.state in ('draft', 'delivered'))
        if payable_lines:
            payable_lines.action_disbursed()

        payable_recurring = self.welfare_recurring_line_ids.sudo().filtered(lambda l: l.state in ('draft', 'delivered'))
        if payable_recurring:
            payable_recurring.action_disbursed()

    def _reset_welfare_lines(self, lines, picking_field):
        """Lines to be paid again: back to Delivery Created when their
        delivery or bill was already made (else the scheduled actions would
        make a second one), else Draft."""
        pickings = self.env['stock.picking'].sudo().search(
            [(picking_field, 'in', lines.ids), ('state', '!=', 'cancel')])
        delivered = lines.filtered(lambda l: l.bill_id or l in pickings[picking_field])
        delivered.write({'state': 'delivered'})
        (lines - delivered).write({'state': 'draft'})

    def _bounce_welfare(self):
        self.ensure_one()
        lines = self.welfare_line_ids.sudo()
        recurring_lines = self.welfare_recurring_line_ids.sudo()

        if lines:
            self._reset_welfare_lines(lines, 'welfare_line_id')
            lines.mapped('welfare_id').filtered(
                lambda w: w.state == 'disbursed'
            ).write({'state': 'approve'})

        if recurring_lines:
            self._reset_welfare_lines(recurring_lines, 'recurring_line_id')
            recurring_lines.mapped('welfare_id').filtered(
                lambda w: w.state == 'disbursed'
            ).write({'state': 'recurring'})

    def action_clear(self):
        res = super().action_clear()
        for rec in self.filtered(lambda c: c.source_model == 'welfare'):
            rec.sudo()._clear_welfare()
        return res

    def action_bounce(self):
        res = super().action_bounce()
        for rec in self.filtered(lambda c: c.source_model == 'welfare'):
            rec.sudo()._bounce_welfare()
        return res

    def action_cancel(self):
        res = super().action_cancel()
        for rec in self.filtered(lambda c: c.source_model == 'welfare'):
            rec.sudo()._bounce_welfare()  # same reset as bounce
        return res


class POSOrder(models.Model):
    _inherit = 'pos.order'

    def _bn_reverse_programs(self, reason):
        """Its welfare cheque cancelled before deposit: the welfare lines it
        paid are back to be paid (same reset as a bounce)."""
        res = super()._bn_reverse_programs(reason)
        if self.env.context.get('bn_after_bounce'):
            return res  # its bounce already put the lines back to be paid
        paid_otherwise = self.sudo().filtered(lambda order: order.pos_cheque_id.source_model != 'welfare' and any(
            line.bn_program in ('welfare', 'welfare_return') for line in order.lines))
        if paid_otherwise:
            raise UserError(_(
                '%s paid out or took back Welfare money: it is not refunded. Take welfare money back with the '
                'Welfare Return POS Action.', ', '.join(paid_otherwise.mapped('name'))))
        for cheque in self.sudo().pos_cheque_id.filtered(lambda c: c.source_model == 'welfare'):
            cheque._bounce_welfare()
            for request in (cheque.welfare_line_ids.welfare_id | cheque.welfare_recurring_line_ids.welfare_id):
                request.message_post(body=_(
                    'The payment of cheque %(cheque)s was taken back (%(reason)s): its lines are to be paid again.',
                    cheque=cheque.name, reason=reason))
        return res

    def _prepare_pos_cheque_vals(self, ui_order, vals):
        vals = super()._prepare_pos_cheque_vals(ui_order, vals)
        welfare_data = (ui_order.get('extra_data') or {}).get('welfare')
        if welfare_data:
            vals['source_model'] = 'welfare'
            vals['source_record_id'] = welfare_data.get('welfare_id')
            line_ids = [l['id'] for l in (welfare_data.get('welfare_line_ids') or []) if l.get('id')]
            recurring_ids = [l['id'] for l in (welfare_data.get('recurring_line_ids') or []) if l.get('id')]
            if line_ids:
                vals['welfare_line_ids'] = [(6, 0, line_ids)]
            if recurring_ids:
                vals['welfare_recurring_line_ids'] = [(6, 0, recurring_ids)]
        return vals

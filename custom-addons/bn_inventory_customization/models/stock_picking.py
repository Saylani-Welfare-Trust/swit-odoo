from odoo import api, models, fields, _
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _inherit = 'stock.picking'
    
    bill_amount = fields.Float("Bill Amount")

    # Why this receipt was closed without a backorder, or cancelled
    receipt_reason_ids = fields.One2many('purchase.receipt.reason', 'picking_id', string='Reasons')

    show_create_bill = fields.Boolean(
        string="Show Create Bill Button",
        compute="_compute_show_create_bill"
    )
    # The vendor bills made from this receipt ("Confirm to Bill")
    vendor_bill_ids = fields.Many2many(
        'account.move', 'account_move_receipt_picking_rel', 'picking_id', 'move_id',
        string='Vendor Bills', copy=False, readonly=True)
    vendor_bill_count = fields.Integer(compute='_compute_vendor_bill_count')
    is_billed = fields.Boolean(
        'Billed', compute='_compute_vendor_bill_count', search='_search_is_billed',
        help='A vendor bill (not cancelled) was made from this receipt.')

    remark = fields.Text(string="Remark")

    @api.depends('vendor_bill_ids.state')
    def _compute_vendor_bill_count(self):
        for picking in self:
            bills = picking.vendor_bill_ids.filtered(lambda m: m.state != 'cancel')
            picking.vendor_bill_count = len(bills)
            picking.is_billed = bool(bills)

    def _search_is_billed(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            raise UserError(_('Unsupported search.'))
        billed = self.search([('vendor_bill_ids.state', '!=', 'cancel')]).ids
        return [('id', 'in' if (operator == '=') == value else 'not in', billed)]

    @api.depends('state', 'picking_type_code', 'purchase_id.invoice_status', 'vendor_bill_ids.state')
    def _compute_show_create_bill(self):
        """A done receipt of a purchase order, not billed yet, with something
        left to bill."""
        for picking in self:
            picking.show_create_bill = (
                picking.state == 'done'
                and picking.picking_type_code == 'incoming'
                and bool(picking.purchase_id)
                and picking.purchase_id.invoice_status == 'to invoice'
                and not picking.is_billed
                and any(qty > 0 for qty in picking._bill_quantities().values())
            )

    def _bill_quantities(self):
        """{purchase order line: quantity to bill} for these receipts: what they
        received of each line (in the line's unit), less what was returned of
        it, at most what the line still has to bill."""
        received = {}
        for picking in self:
            moves = picking.move_ids.filtered(lambda m: m.state == 'done' and m.purchase_line_id)
            returned = self.env['stock.move'].search([
                ('origin_returned_move_id', 'in', moves.ids), ('state', '=', 'done')])
            for move in moves:
                line = move.purchase_line_id
                qty = move.product_uom._compute_quantity(move.quantity, line.product_uom)
                received[line] = received.get(line, 0.0) + qty
            for move in returned:
                line = move.origin_returned_move_id.purchase_line_id
                qty = move.product_uom._compute_quantity(move.quantity, line.product_uom)
                received[line] = received.get(line, 0.0) - qty
        return {line: max(min(qty, line.qty_to_invoice), 0.0) for line, qty in received.items()}

    def action_create_bill(self):
        """One vendor bill for the selected receipts of a purchase order: the
        quantities they received (less returns), linked to the bill."""
        if not self:
            raise UserError(_('Select the receipts to bill.'))
        orders = self.purchase_id
        if len(orders) != 1 or any(not picking.purchase_id for picking in self):
            raise UserError(_('Select receipts of one purchase order: one bill is made per purchase order.'))
        not_ready = self.filtered(lambda p: not p.show_create_bill)
        if not_ready:
            raise UserError(_(
                'These receipts cannot be billed (not done, billed already, or nothing left to bill):\n%s',
                '\n'.join('• %s' % p.display_name for p in not_ready)))
        order = orders
        quantities = self._bill_quantities()
        bill_lines = []
        for line in order.order_line.filtered(lambda l: not l.display_type):
            qty = quantities.get(line, 0.0)
            if qty <= 0:
                continue
            vals = line.with_context(bn_bill_pickings=self.ids)._prepare_account_move_line()
            vals['quantity'] = qty
            bill_lines.append((0, 0, vals))
        if not bill_lines:
            raise UserError(_('There is nothing to bill for these receipts.'))
        invoice_vals = order.with_company(order.company_id)._prepare_invoice()
        invoice_vals['invoice_line_ids'] = bill_lines
        invoice_vals['receipt_picking_ids'] = [(6, 0, self.ids)]
        bill = self.env['account.move'].with_company(order.company_id).with_context(
            default_move_type='in_invoice').create(invoice_vals)
        bill.message_post(body=_('Bill of the receipts %s.', ', '.join(self.mapped('name'))))
        return {
            'type': 'ir.actions.act_window', 'name': _('Vendor Bill'), 'res_model': 'account.move',
            'res_id': bill.id, 'view_mode': 'form', 'views': [(self.env.ref('account.view_move_form').id, 'form')],
            'context': {'default_move_type': 'in_invoice'},
        }

    def action_view_vendor_bills(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Vendor Bills of %s', self.name), 'res_model': 'account.move',
            'view_mode': 'tree,form', 'domain': [('id', 'in', self.vendor_bill_ids.ids)],
            'context': {'default_move_type': 'in_invoice', 'create': False},
        }

    show_receive_by_weight = fields.Boolean(
        string="Show Receive by Weight Button",
        compute="_compute_show_receive_by_weight"
    )

    def _compute_show_receive_by_weight(self):
        for picking in self:
            picking.show_receive_by_weight = picking.picking_type_code == 'incoming' and any(
                move.product_id.check_stock and move.state not in ('done', 'cancel') for move in picking.move_ids
            )

    def open_receive_by_weight_wizard(self):
        """
        Open the receive-by-weight wizard for this picking.
        - If an existing unsent/unfinished wizard exists for this picking (is_received=False),
          open that one so saved data is preserved.
        - Otherwise create a new wizard and pre-populate lines from picking moves.
        """
        self.ensure_one()
        Wizard = self.env['receive.by.weight']

        # Try to find an existing (not yet completed) wizard for this picking
        existing = Wizard.search([('picking_id', '=', self.id), ('is_received', '=', False)], limit=1)
        if existing:
            # Found previously saved wizard — open it (preserves line_ids)
            return {
                'name': 'Receive by Weight',
                'type': 'ir.actions.act_window',
                'res_model': 'receive.by.weight',
                'view_mode': 'form',
                'target': 'new',
                'res_id': existing.id,
            }

        # No existing wizard: one line per unit of the livestock moves
        lines = Wizard._unit_lines(self)
        if not lines:
            raise UserError(_('There is no livestock unit left to receive on %s.') % self.name)

        wizard = Wizard.create({
            'picking_id': self.id,
            'line_ids': lines,
        })

        return {
            'name': 'Receive by Weight',
            'type': 'ir.actions.act_window',
            'res_model': 'receive.by.weight',
            'view_mode': 'form',
            'target': 'new',
            'res_id': wizard.id,
        }

    def action_open_receipt_cancel_reason(self):
        """Cancel on a Purchase Order's receipt: the reason is asked first, and
        kept on that Purchase Order."""
        return self._open_receipt_reason_wizard('cancel')

    def _open_receipt_reason_wizard(self, reason_type, backorder_confirmation=False, validate_pickings=False):
        # The wizard is created here rather than through default_* context
        # keys, which would leak into the records created by the validation.
        wizard = self.env['receipt.reason.wizard'].create({
            'picking_ids': [(6, 0, self.ids)],
            'reason_type': reason_type,
            'backorder_confirmation_id': backorder_confirmation and backorder_confirmation.id,
            'validate_picking_ids': [(6, 0, validate_pickings.ids if validate_pickings else [])],
        })
        return {
            'name': _('No Backorder Reason') if reason_type == 'no_backorder' else _('Cancel Reason'),
            'type': 'ir.actions.act_window',
            'res_model': 'receipt.reason.wizard',
            'view_mode': 'form',
            'target': 'new',
            'res_id': wizard.id,
        }
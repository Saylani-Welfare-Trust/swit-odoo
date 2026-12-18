from odoo import models, fields, api, _
from odoo.exceptions import UserError


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'


    comparative_count = fields.Integer('Comparative Count', compute="_set_comparative_count")

    cxo_approved = fields.Boolean('CXO Approved', copy=False, tracking=True)
    cxo_approved_by = fields.Many2one('res.users', string='CXO Approved By', readonly=True, copy=False)
    cxo_approved_date = fields.Datetime(string='CXO Approved On', readonly=True, copy=False)

    hod_approved = fields.Boolean('HOD Approved', copy=False, tracking=True)
    hod_approved_by = fields.Many2one('res.users', string='HOD Approved By', readonly=True, copy=False)
    hod_approved_date = fields.Datetime(string='HOD Approved On', readonly=True, copy=False)

    payment_status = fields.Selection(
        [('draft', 'Draft'), ('paid', 'Paid')], string='Payment Status',
        compute='_compute_payment_status', store=True, copy=False,
        help='Paid once the order has vendor bills and the payment of every one of them has been '
             'registered; Draft while it has no bill yet, or a bill is unpaid or only partly paid.')

    @api.depends('order_line.invoice_lines.move_id.move_type',
                 'order_line.invoice_lines.move_id.state',
                 'order_line.invoice_lines.move_id.payment_state')
    def _compute_payment_status(self):
        for order in self:
            # its vendor bills (not the refunds), a cancelled one aside
            bills = order.order_line.invoice_lines.move_id.filtered(
                lambda move: move.move_type == 'in_invoice' and move.state != 'cancel')
            # in_payment: the payment is registered, not yet matched with the bank statement
            order.payment_status = 'paid' if bills and all(
                bill.state == 'posted' and bill.payment_state in ('paid', 'in_payment')
                for bill in bills) else 'draft'

    def _check_po_approval(self, group, label):
        if not self.env.user.has_group(group):
            raise UserError(_('You are not allowed to give %s.') % label)
        for order in self:
            if order.state not in ('draft', 'sent'):
                raise UserError(_('%(label)s is only possible on an RFQ, not on %(name)s.') % {
                    'label': label, 'name': order.display_name})

    def action_cxo_approve_po(self):
        self._check_po_approval('bn_purchase_customization.purchase_cxo_group', _('CXO Approval'))
        for order in self:
            if order.cxo_approved:
                raise UserError(_('RFQ %s is already CXO approved.') % order.display_name)
            order.write({
                'cxo_approved': True,
                'cxo_approved_by': self.env.user.id,
                'cxo_approved_date': fields.Datetime.now(),
            })

    def action_hod_approve_po(self):
        self._check_po_approval('bn_purchase_customization.purchase_hod_group', _('HOD Approval'))
        for order in self:
            if order.hod_approved:
                raise UserError(_('RFQ %s is already HOD approved.') % order.display_name)
            if not order.cxo_approved:
                raise UserError(_('CXO approval is required before HOD approval.'))
            order.write({
                'hod_approved': True,
                'hod_approved_by': self.env.user.id,
                'hod_approved_date': fields.Datetime.now(),
            })


    def _set_comparative_count(self):
        for rec in self:
            rec.comparative_count = 0

            if rec.requisition_id:
                # a count only: roles that read orders may not read requisitions
                rec.comparative_count = len(rec.requisition_id.sudo().purchase_ids.filtered(lambda p: p.id != rec.id))

    def action_open_comparative_analysis(self):
        purchase_ids = self.requisition_id.purchase_ids.filtered(lambda p: p.id != self.id)


        return {
            'type': 'ir.actions.act_window',
            'name': 'Request for Quotations',
            'res_model': 'purchase.order',
            'view_mode': 'tree,form',
            'domain': [('id', 'in', purchase_ids.ids)],
            'context': {
                'create': 0
            }
        }
        
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            # Don't assign the PO sequence when creating an RFQ
            vals['name'] = '/'
        return super().create(vals_list)

    def button_confirm(self):
        for order in self:
            if not (order.cxo_approved and order.hod_approved):
                raise UserError(_(
                    'Purchase order %s cannot be confirmed until it has both CXO approval '
                    'and HOD approval.'
                ) % (order.name if order.name != '/' else order.display_name))
            if order.name == '/':
                order.name = self.env['ir.sequence'].next_by_code(
                    'purchase.order'
                ) or '/'
        return super().button_confirm()

    def button_approve(self, force=False):
        """A confirmed order is locked straight away, whatever the company's
        "Lock Confirmed Orders" setting: nothing on it can be edited any more
        unless a Purchase Administrator unlocks it."""
        pending = self.filtered(lambda order: order.state not in ('purchase', 'done'))
        # Odoo's approve can be called on its own (RPC): the approvals that
        # Confirm Order asks for are checked here too
        for order in pending:
            if order.state == 'cancel':
                raise UserError(_('Purchase order %s is cancelled.') % order.display_name)
            if not (order.cxo_approved and order.hod_approved):
                raise UserError(_('Purchase order %s cannot be confirmed until it has both CXO approval '
                                  'and HOD approval.') % order.display_name)
        res = super().button_approve(force=force)
        pending.filtered(lambda order: order.state == 'purchase').write({'state': 'done'})
        return res

    def button_draft(self):
        # Odoo's Set to Draft is offered on a cancelled order only
        for order in self:
            if order.state != 'cancel':
                raise UserError(_('Only a cancelled purchase order can be set back to draft: %s.')
                                % order.display_name)
        return super().button_draft()


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    on_hand_qty = fields.Float(
        string='On Hand',
        compute='_compute_on_hand_qty', compute_sudo=True
    )

    last_purchase_amount = fields.Float(
        string="Last Purchase Amount",
        compute='_compute_last_purchase_amount'
    )


    @api.depends('product_id')
    def _compute_on_hand_qty(self):
        for line in self:
            line.on_hand_qty = line.product_id.qty_available if line.product_id else 0.0

    @api.depends('product_id')
    def _compute_last_purchase_amount(self):
        for line in self:
            line.last_purchase_amount = 0.0

            if not line.product_id:
                continue

            domain = [
                ('state', 'in', ('purchase', 'done')),
                ('order_line.product_id', '=', line.product_id.id),
            ]

            if line.order_id.id:
                domain.append(('id', '!=', line.order_id.id))

            previous_po = self.env['purchase.order'].search(
                domain,
                order='date_approve desc',
                limit=1
            )

            if previous_po:
                previous_line = previous_po.order_line.filtered(
                    lambda l: l.product_id == line.product_id
                )[:1]
                line.last_purchase_amount = previous_line.price_unit
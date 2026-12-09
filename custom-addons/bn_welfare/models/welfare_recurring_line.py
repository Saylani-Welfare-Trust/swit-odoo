from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError
import logging
from .welfare_line import create_return_receipt
_logger = logging.getLogger(__name__)


state_selection = [
    ('draft', 'Draft'),
    ('delivered', 'Delivery Created'),
    ('pending', 'Pending'),
    ('collected', 'Collected'),
    ('disbursed', 'Disbursed'),
    ('return', 'Returned'),  

]

collection_point_selection = [
    ('bank', 'Bank'),
    ('branch', 'Branch'),
]

payment_type_selection = [
    ('self', 'Self'),
    ('assigned_officer', 'Assigned Officer (Marfat)'),
]


class WelfareRecurringLine(models.Model):

    _name = 'welfare.recurring.line'

    _inherit = ['pos.link.mixin']
    _description = "Welfare Recurring Line"


    welfare_id = fields.Many2one('welfare', string="Welfare")
    name = fields.Char('Name', compute='_compute_name', store=True)
    employee_category_id_officer = fields.Many2one('hr.employee.category', string='Officer Employee Category', default=lambda self: self.env.ref('bn_welfare.assigned_officer_hr_employee_category', raise_if_not_found=False).id)
        
    donee_id = fields.Many2one('res.partner', string="Donee", related='welfare_id.donee_id', store=True)
    # the products of its welfare line: Is Welfare, or the HOD products added at HOD Approval
    product_id = fields.Many2one('product.product', string="Product",
                                 domain="['|', ('product_tmpl_id.is_welfare', '=', True), ('product_tmpl_id.is_hod', '=', True)]")
    analytic_account_id = fields.Many2one('account.analytic.account', string="Branch", index='btree_not_null')
    analytic_account_domain = fields.Char('Analytic Account Domain', compute='_compute_analytic_account_domain', default="[]", store=True)
    disbursement_category_id = fields.Many2one('disbursement.category', string="Disbursement Category")
    currency_id = fields.Many2one('res.currency', 'Currency', default=lambda self: self.env.company.currency_id)
    disbursement_application_type_id = fields.Many2one('disbursement.application.type', string="Disbursement Application Type")
    bill_id = fields.Many2one('account.move', string="Bill", readonly=True)
    return_bill_id = fields.Many2one('account.move', string="Return Receipt", readonly=True, copy=False)

    collection_point = fields.Selection(selection=collection_point_selection, string="Collection Point")
    payment_type = fields.Selection(selection=payment_type_selection, string="Payment Type", default='self', store=True)
    assigned_officer_id = fields.Many2one('hr.employee', string="Assigned Officer (Marfat)", domain="[('category_ids', 'in', [employee_category_id_officer])]")

    collection_date = fields.Date('Collection Date', default=fields.Date.context_today)

    amount = fields.Monetary('Amount', currency_field='currency_id')
    quantity = fields.Float('Quantity', default=1.0)
    on_hand_qty = fields.Float(
        string='On Hand', compute='_compute_on_hand_qty', compute_sudo=True, digits='Product Unit of Measure',
        help="On hand in the warehouse of the line's Branch / Site.")
    stock_uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')

    @api.depends('product_id', 'node_id')
    def _compute_on_hand_qty(self):
        # in the warehouse of the line's Branch / Site
        Warehouse = self.env['stock.warehouse']
        for rec in self:
            rec.on_hand_qty = Warehouse._on_hand_for_branch(rec.product_id, rec.node_id)

    state = fields.Selection(selection=state_selection, string="State", default='draft')
    
    show_deliver_button = fields.Boolean(string="Show Deliver Button", compute='_compute_show_deliver_button', store=False)
    media_ids = fields.Many2many(
        'ir.attachment',
        'welfare_recurring_line_media_rel',
        'recurring_line_id',
        'attachment_id',
        string='Media (Images/Videos)',
    )
    media_count = fields.Integer(compute='_compute_media_count', string='Media Count')

    @api.depends('media_ids')
    def _compute_media_count(self):
        for rec in self:
            rec.media_count = len(rec.media_ids)    
    def write(self, vals):
        return super().write(vals)
    
    @api.model
    def _auto_mark_as_delivered_today(self):
        today = fields.Date.today()
        # Recurring lines exist once "Create Recurring Orders" moved the application to Recurring;
        # <= today so a month whose date passed is still delivered
        lines = self.search([('collection_date', '<=', today),
                             ('state', '=', 'draft'),
                             ('disbursement_category_id.name', '=', 'In Kind'),
                            ('welfare_id.state', '=', 'recurring'),
                            # empty: In Kind lines whose branch was never filled in (read-only for In Kind)
                            ('collection_point', 'in', ['branch', False]),
                            ('welfare_id.order_type', '=', 'recurring')
                            ])
        # _logger.info(f"rec_line: {lines.read()}")
        for line in lines:
            try:
                with self.env.cr.savepoint():
                    line.action_delivered()
            except Exception:
                _logger.exception("Could not create delivery for welfare %s recurring line %s", line.welfare_id.name, line.id)
    
    @api.model
    def _auto_create_bills_for_cash_bank(self):
        """Scheduled action to create bills for Cash + Bank collection on collection date"""
        today = fields.Date.today()
        cash_category = self.env.ref('bn_welfare.disbursement_category_Cash', raise_if_not_found=False)
        
        if not cash_category:
            return
        
        lines = self.search([
            ('collection_date', '<=', today),
            ('state', '=', 'draft'),
            ('disbursement_category_id', '=', cash_category.id),
            ('collection_point', '=', 'bank'),
            ('bill_id', '=', False),
            # recurring lines exist once Create Recurring Orders moved the welfare to Recurring
            ('welfare_id.state', '=', 'recurring'),
            ('welfare_id.order_type', 'in', ['recurring'])

        ])
        
        for line in lines:
            try:
                with self.env.cr.savepoint():
                    line._create_bill()
                    # delivered once its bill exists (no donee: no bill, left as is)
                    if line.bill_id:
                        line.state = 'delivered'
            except Exception:
                # the other lines still get their bill
                _logger.exception("Could not create the bill of welfare %s recurring line %s", line.welfare_id.name, line.id)
    
    def _create_bill(self):
        """Create vendor bill for Cash + Bank collection"""
        if not self.welfare_id.donee_id:
            return
        
        # Get expense account from product or use default
        account = self.product_id.property_account_expense_id or \
                  self.product_id.categ_id.property_account_expense_categ_id
        
        if not account:
            raise UserError(_('Set an expense account on %s or its category.') % self.product_id.display_name)
        
        invoice_line_vals = {
            'product_id': self.product_id.id,
            'name': self.product_id.name or 'Welfare Payment',
            'quantity': self.quantity,
            # amount is the total of the line (see welfare.action_create_recurring_order)
            'price_unit': self.amount / self.quantity if self.quantity else self.amount,
            'account_id': account.id if account else False,
            # journal items carry the branch as an analytic distribution
            'analytic_distribution': {str(self.analytic_account_id.id): 100} if self.analytic_account_id else False,
        }
        
        bill_vals = {
            'move_type': 'in_invoice',
            'partner_id': self.welfare_id.donee_id.id,
            'invoice_date': self.collection_date,
            'date': self.collection_date,
            'ref': self.name,
            'invoice_line_ids': [(0, 0, invoice_line_vals)],
            'recurring_line_id': self.id,
        }
        
        bill = self.env['account.move'].with_context(default_source_record_ref='%s,%s' % (self[:1]._name, self[:1].id)).create(bill_vals)
        self.bill_id = bill.id
        
        # Auto-post the bill
        bill.action_post()
        
        return bill

    def open_recurring_disbursement_popup(self):
        self.ensure_one()
        popup = self.env['welfare.recurring.line.disbursement.popup'].create({
            'recurring_line_id': self.id,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': 'Recurring Disbursement Details',
            'res_model': 'welfare.recurring.line.disbursement.popup',
            'res_id': popup.id,
            'view_mode': 'form',
            'view_id': self.env.ref('bn_welfare.view_welfare_recurring_line_disbursement_popup_form').id,
            'target': 'new',
        }

    def _check_welfare_payable(self):
        self.ensure_one()
        if self.welfare_id.state != 'recurring':
            raise ValidationError(_('%s is not in Recurring status: its recurring lines cannot be paid.') % self.welfare_id.name)

    @api.model
    def pos_check_payable(self, ids):
        """POS: called before the payment is validated (see welfare.line)."""
        for line in self.browse(ids):
            if line.state not in ('draft', 'delivered'):
                raise ValidationError(_("Recurring welfare line %s is already %s.") % (
                    line.display_name, dict(self._fields['state'].selection).get(line.state)))
            line._check_welfare_payable()
        return True

    def action_disbursed(self):
        # Mark as disbursed or collected based on payment type, then update welfare if all lines are delivered/disbursed
        for line in self:
            if line.state not in ['draft', 'delivered']:
                raise ValidationError(_(
                    "This recurring welfare line cannot be paid again. "
                    "Current state is '%s'. Only Draft or Delivery Created lines can be paid."
                ) % line.state)

            line._check_welfare_payable()

            line.state = 'collected' if line.payment_type == 'assigned_officer' else 'disbursed'
        # # For Cash + Bank, check if bill is paid
        
            if line.welfare_id:
                line.welfare_id._auto_disburse_if_all_lines_delivered()
    
    @api.depends('welfare_id')
    def _compute_name(self):
            for rec in self:
                rec.name = rec.welfare_id.name if rec.welfare_id else ''
    
    @api.depends('disbursement_application_type_id')
    def _compute_analytic_account_domain(self):
        for rec in self:
            rec.analytic_account_domain = "[]"
            if rec.disbursement_application_type_id and rec.disbursement_application_type_id.analytic_account_ids:
                analytic_account_ids = rec.disbursement_application_type_id.analytic_account_ids.ids
                rec.analytic_account_domain = str([('id', 'in', analytic_account_ids)])
    
    @api.onchange('disbursement_application_type_id')
    def _onchange_disbursement_application_type_id(self):
        """Take the category set on the application type in master setup"""
        if self.disbursement_application_type_id.disbursement_category_id:
            self.disbursement_category_id = self.disbursement_application_type_id.disbursement_category_id

    @api.onchange('disbursement_category_id')
    @api.onchange('disbursement_category_id')
    def _onchange_disbursement_category_id(self):
        """Auto-select branch for In Kind category"""
        # By name: older databases have two "In Kind" categories (master setup and welfare data)
        if self.disbursement_category_id.name == 'In Kind':
            self.collection_point = 'branch'
    
    @api.depends('disbursement_category_id', 'state')
    def _compute_show_deliver_button(self):
        in_kind_category = self.env.ref('bn_welfare.disbursement_category_in_kind', raise_if_not_found=False)
        cash_category = self.env.ref('bn_welfare.disbursement_category_Cash', raise_if_not_found=False)
        for rec in self:
            rec.show_deliver_button = False
            if rec.disbursement_category_id:
                if in_kind_category and rec.disbursement_category_id.id == in_kind_category.id:
                    # Only show if state is not delivered or disbursed
                    if rec.state not in ['delivered', 'disbursed']:
                        rec.show_deliver_button = True
                elif cash_category and rec.disbursement_category_id.id == cash_category.id:
                    rec.show_deliver_button = False

    def action_delivered(self):
        for line in self:
            line._action_delivered_one()

    def _action_delivered_one(self):
            if self.state != 'draft':
                raise ValidationError(_('A delivery is only created for a Draft line (%s).') % self.display_name)
            # By name: older databases have two "In Kind" categories (master setup and welfare data)
            if self.disbursement_category_id.name == 'In Kind':
                StockPicking = self.env['stock.picking']
                StockMove = self.env['stock.move']
                StockMoveLine = self.env['stock.move.line']
                
                picking_type, location_src, location_dest = self.env['welfare.line']._get_delivery_locations(
                    self.analytic_account_id, needs=[(self.product_id, self.quantity)])
                
                picking_vals = {
                    'partner_id': self.donee_id.id,
                    'picking_type_id': picking_type.id,
                    'location_id': location_src.id if location_src else False,
                    'location_dest_id': location_dest.id if location_dest else False,
                    'origin': self.name,
                    'source_record_ref': '%s,%s' % (self._name, self.id),
                    'recurring_line_id': self.id,
                }
                picking = StockPicking.create(picking_vals)
                move_vals = {
                    'name': self.product_id.display_name,
                    'product_id': self.product_id.id,
                    'product_uom_qty': self.quantity,
                    'product_uom': self.product_id.uom_id.id,
                    'picking_id': picking.id,
                    'location_id': location_src.id if location_src else False,
                    'location_dest_id': location_dest.id if location_dest else False,
                }
                move = StockMove.create(move_vals)
                move_line_vals = {
                    'move_id': move.id,
                    'product_id': self.product_id.id,
                    'product_uom_id': self.product_id.uom_id.id,
                    'quantity': self.quantity,
                    'picking_id': picking.id,
                    'location_id': location_src.id if location_src else False,
                    'location_dest_id': location_dest.id if location_dest else False,
                }
                StockMoveLine.create(move_line_vals)
                picking.action_assign()
                self.state = 'delivered'
    def action_return_to_draft(self):
        """Allow returning a line to draft state and record state to hod approve for re-processing"""
        for line in self:
            if line.state != 'return':
                raise ValidationError(_(
                    "Only lines in 'Return' state can be moved back to Draft. "
                    "Current state: %s. Only 'Return' lines can be reset." % line.state
                ))
        
        self.write({'state': 'draft'})
        self.welfare_id.write({'state': 'recurring'})
        return {
            'type': 'ir.actions.client',
            'tag': 'reload',
        }
    def action_return_to_pos(self, **kwargs):
        self.ensure_one()

        if self.payment_type != 'assigned_officer':
            raise ValidationError(_(
                "Return is only allowed for 'Assigned Officer (Marfat)' payment type. "
                "Current payment type: %s"
            ) % self.payment_type)

        if self.state != 'pending':
            raise ValidationError(_(
                "Return is only allowed for recurring lines in 'Pending' state. "
                "Current state: %s. Only 'Pending' lines can be returned."
            ) % self.state)

        if not self.welfare_id.donee_id:
            raise ValidationError(_("No donee associated with this recurring welfare line."))

        # the money comes back in cash, as for a one-time return
        receipt = create_return_receipt(self, self.amount)
        self.write({'state': 'return', 'return_bill_id': receipt.id})
        self.welfare_id.write({'state': 'return'})
        self.welfare_id._message_log(body=_(
            "Recurring welfare line returned from POS. Product: %s, Amount: %s. "
            "Welfare and line are in Returned status until the line is set back to Draft."
        ) % (self.product_id.name, self.amount))

        return True

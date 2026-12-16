from markupsafe import Markup

from odoo import models, fields, api, _
from odoo.exceptions import AccessError, ValidationError, UserError


class MemberApproval(models.Model):

    _name = 'material.request'
    _description = 'Member Approval - Internal Transfer Request'
    _inherit = ['step.activity.mixin', 'mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char('Reference', default='New', readonly=True, copy=False, tracking=True)
    
    # Request Details
    user_id = fields.Many2one('res.users', string='Requested By', default=lambda self: self.env.user, readonly=True, tracking=True)
    department_id = fields.Many2one(related='user_id.employee_id.department_id', string="Department", store=True)
    # Kept for the requests made before Purchase Requests were created by hand
    # (they were created at approval then): history only.
    purchase_request_id = fields.Many2one('purchase.requisition', string="Purchase Request", readonly=True, copy=False)
    auto_purchase_request_id = fields.Many2one('purchase.requisition', string="Auto Purchase Request (Stock Shortage)", readonly=True, copy=False, help="Purchase Request created at approval for the shortage, before Purchase Requests were created by hand.")
    # The Purchase Requests this request's shortage is on: a purchaser selects
    # the request on a Purchase Request (its Material Requests).
    purchase_requisition_ids = fields.Many2many(
        'purchase.requisition', 'purchase_requisition_material_request_rel', 'material_request_id', 'requisition_id',
        string='Purchase Requests', readonly=True, copy=False)
    picking_ids = fields.One2many('stock.picking', 'material_request_id', string='Transfers', readonly=True)
    # Counted as superuser: approvers (Admin, Audit, CFO, COO) need not have Inventory rights.
    transfer_count = fields.Integer('Transfer Count', compute='_compute_transfer_count', compute_sudo=True)
    # Not available at the source location at approval: to purchase. Set at
    # approval on each line (shortage_qty); the request is then offered on
    # Purchase Requests.
    has_shortage = fields.Boolean(
        'Shortage', compute='_compute_has_shortage', store=True, index=True,
        help='Part of the request was not available at the source location at approval: it is to be purchased.')
    shortage_warning = fields.Boolean(
        'Not enough stock', compute='_compute_shortage_warning', compute_sudo=True,
        help='Some products are not available in the quantity requested at the source location now.')
    has_remaining = fields.Boolean(
        'Remaining to transfer', compute='_compute_has_remaining', compute_sudo=True,
        help='Part of the request is not on a transfer yet (it was short at approval).')
    is_requisition_free = fields.Boolean(
        'Shortage Left to Purchase', compute='_compute_is_requisition_free', search='_search_is_requisition_free',
        help='Part of the shortage of this request is on no open (not cancelled) Purchase Request: a Purchase '
             'Request can take it (a quantity lowered or a line removed on a Purchase Request comes back here).')
    purchase_requisition_count = fields.Integer(
        string='Purchase Request Count', compute='_compute_purchase_requisition_count')
    # what was bought for it: Purchase Orders, their receipts and vendor bills
    purchase_order_count = fields.Integer(string='Purchase Orders', compute='_compute_purchase_documents')
    purchase_receipt_count = fields.Integer(string='Receipts', compute='_compute_purchase_documents')
    vendor_bill_count = fields.Integer(string='Vendor Bills', compute='_compute_purchase_documents')
    
    product_id = fields.Many2one(related='line_ids.product_id', string="Product")
   
    request_date = fields.Date('Request Date', default=fields.Date.today, readonly=True, tracking=True)
    
    # Source and Destination Locations
    source_location_id = fields.Many2one(
        'stock.location', 
        string='Source Location',
        tracking=True
    )

    source_location_domain = fields.Char(
        compute='_compute_source_location_domain',
        store=False
    )

    allowed_location_ids = fields.Many2many(
        'stock.location',
        related='user_id.scope_location_ids',
        string='Allowed Locations',
        readonly=True,
        store=False
    )


    dest_location_id = fields.Many2one(
        'stock.location',
        string='Destination Location',
        tracking=True
    )

    is_in_budget = fields.Boolean('In Budget', readonly=True, copy=False, tracking=True)
    budget_amount = fields.Float('Available Budget', readonly=True, copy=False)
    
    # Amounts
    currency_id = fields.Many2one('res.currency', string='Currency', default=lambda self: self.env.company.currency_id)
    total_amount = fields.Monetary('Total Amount', compute='_compute_total_amount', store=True, currency_field='currency_id')
    
    # Approvals
    cfo_approved = fields.Boolean('CFO Approved', readonly=True, copy=False, tracking=True)
    coo_approved = fields.Boolean('COO Approved', readonly=True, copy=False, tracking=True)
    hod_approved_by = fields.Many2one('res.users', string='HOD Approved By', readonly=True, copy=False, tracking=True)
    hod_approved_date = fields.Datetime('HOD Approved On', readonly=True, copy=False)
    is_current_user_hod = fields.Boolean(
        compute='_compute_is_current_user_hod',
        help='Whether the current user is the manager of the requesting department (may HOD approve).')
    
    # State
    state = fields.Selection([
        ('draft', 'Draft'),
        ('hod_approval', 'HOD Approval'),
        ('committee_approval', 'Budget Approval'),
        ('pending', 'Waiting for Delivery'),
        ('done', 'Done'),
        ('purchase_request', 'Purchase Request'),
        ('rejected', 'Rejected'),
    ], string='Status', default='draft', readonly=True, copy=False, tracking=True)

    request_type = fields.Selection([
        ('internal', 'Internal'),
        ('purchase_request', 'Purchase Request'),
    ], string='Request Type', default='internal')
    
    # Picking
    picking_id = fields.Many2one('stock.picking', string='Internal Transfer', readonly=True, copy=False)
    shortage_picking_id = fields.Many2one('stock.picking', string='Shortage Internal Transfer', readonly=True, copy=False)
    
    # Lines
    line_ids = fields.One2many('material.request.line', 'approval_id', string='Products', copy=True)
    # Products already on the lines, so the line's product dropdown can hide them.
    selected_product_ids = fields.Many2many(
        'product.product', compute='_compute_selected_product_ids', compute_sudo=True)

    @api.depends('picking_ids')
    def _compute_transfer_count(self):
        for rec in self:
            rec.transfer_count = len(rec.picking_ids)

    @api.depends('line_ids.shortage_qty')
    def _compute_has_shortage(self):
        for rec in self:
            rec.has_shortage = any(line.shortage_qty > 0 for line in rec.line_ids)

    @api.depends('line_ids.live_shortage_qty', 'state')
    def _compute_shortage_warning(self):
        for rec in self:
            rec.shortage_warning = rec.state in ('draft', 'hod_approval', 'committee_approval', 'shariah_hold') \
                and rec.request_type == 'internal' and any(line.live_shortage_qty > 0 for line in rec.line_ids)

    @api.depends('line_ids.remaining_qty', 'state')
    def _compute_has_remaining(self):
        for rec in self:
            rec.has_remaining = rec.state == 'pending' and any(line.remaining_qty > 0 for line in rec.line_ids)

    def _open_requisitions(self):
        """Its Purchase Requests not cancelled (sudo: the requester need not be a purchase user)."""
        return self.sudo().purchase_requisition_ids.filtered(lambda r: r.state != 'cancel')

    def _has_shortage_left_to_requisition(self):
        self.ensure_one()
        return any(line._qty_left_to_requisition() > 0 for line in self.sudo().line_ids)

    @api.depends('purchase_requisition_ids.state', 'line_ids.to_requisition_qty')
    def _compute_is_requisition_free(self):
        for rec in self:
            rec.is_requisition_free = rec._has_shortage_left_to_requisition()

    def _search_is_requisition_free(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            raise UserError(_('Unsupported search.'))
        # sudo: the purchaser need not see the requests' lines by their own rules
        candidates = self.sudo().search([('has_shortage', '=', True)])
        free = candidates.filtered(lambda r: r._has_shortage_left_to_requisition())
        wanted = (operator == '=') == value
        return [('id', 'in' if wanted else 'not in', free.ids)]

    @api.depends('line_ids.product_id')
    def _compute_selected_product_ids(self):
        for rec in self:
            rec.selected_product_ids = rec.line_ids.product_id
    
    # Remarks
    rejection_reason = fields.Text('Rejection Reason', tracking=True)
    committee_remarks = fields.Text('Committee Remarks')
    cfo_remarks = fields.Text('CFO Remarks')
    coo_remarks = fields.Text('COO Remarks')


   
    
    
    @api.depends_context('uid')
    @api.depends('department_id.manager_id')
    def _compute_is_current_user_hod(self):
        employee = self.env.user.employee_id
        for rec in self:
            rec.is_current_user_hod = not rec.department_id or rec.department_id.manager_id == employee

    @api.depends('line_ids.subtotal')
    def _compute_total_amount(self):
        for rec in self:
            rec.total_amount = sum(line.subtotal for line in rec.line_ids)


    @api.depends('user_id.scope_warehouse_ids')
    def _compute_source_location_domain(self):
        for rec in self:
            warehouse_ids = rec.user_id.scope_warehouse_ids.ids or self.env.user.scope_warehouse_ids.ids
            
            if warehouse_ids:
                # the stock locations (not the view ones) of the user's warehouses
                rec.source_location_domain = str([
                    ('warehouse_id', 'in', warehouse_ids), ('usage', '=', 'internal'),
                ])
            else:
                rec.source_location_domain = "[]"


    
    @api.model
    def _move_from_removed_states(self):
        """Requests left in a state that no longer exists ("Budget Checked",
        which Confirm skipped) are moved on to HOD Approval, where Confirm
        now leads. Run at module update."""
        # sudo: run at module update.
        self.sudo().search([('state', '=', 'budget_check')]).with_context(
            tracking_disable=True).write({'state': 'hod_approval'})

    def action_check_budget(self):
        """Check budget per analytic account (supports multiple lines)"""
        self.ensure_one()
        if self.state != 'draft':
            raise ValidationError(_('Only a draft request can be confirmed.'))

        if not self.line_ids:
            raise ValidationError(_('Please add at least one product line.'))

        today = fields.Date.today()

        # Budget check per line (analytic + budget)
        total_available_budget = 0.0
        is_in_budget = True

        for line in self.line_ids:
            # the analytic account set on the product
            analytic = line.product_id.analytic_account_id

            if not analytic:
                raise ValidationError(
                    _('Product "%s" is not linked to any Analytic Account.')
                    % line.product_id.display_name
                )

            budget = line.budget_id
            
            # sudo: practical_amount reads account.budget.post, which only
            # accounting users may access; requesters just need the figure.
            budget_lines = self.env['budget.lines'].sudo().search([
                ('analytic_account_id', '=', analytic.id),  # Use analytic.id directly
                ('budget_id', '=', budget.id),
                ('date_from', '<=', today),
                ('date_to', '>=', today),
            ])
            
            
            available_budget = sum(
                abs(l.practical_amount)
                for l in budget_lines
            )
            total_available_budget += available_budget
            
            if line.subtotal > available_budget:
                is_in_budget = False

        # Set state for approval cycle
        next_state = 'hod_approval'
        self.write({
            'budget_amount': total_available_budget,
            'is_in_budget': is_in_budget,
            'state': next_state,
        })
        return True

    def _shariah_hold_gate(self):
        """Called by every approval step once its own validation has passed.
        Returns a client action when the request has been put on hold (the
        approval must then not go ahead), False otherwise. Overridden by
        bn_procurement_workflow, which knows about the Shariah Law balances."""
        return False

    def action_hod_approve(self):
        """HOD approves the request - next step depends on budget status"""
        self.ensure_one()
        if self.state != 'hod_approval':
            raise ValidationError(_('This request is not in HOD Approval state.'))

        if self.department_id and self.department_id.manager_id.id != self.env.user.employee_id.id:
            raise ValidationError(_('This request can only be approved by its respected Manager.'))

        hold = self._shariah_hold_gate()
        if hold:
            return hold

        self.write({
            'hod_approved_by': self.env.user.id,
            'hod_approved_date': fields.Datetime.now(),
        })

        if self.is_in_budget:
            # Deduct approved amount from available budget
            self.budget_amount = float(self.budget_amount or 0.0) - float(self.total_amount or 0.0)
            if self.budget_amount < 0:
                self.budget_amount = 0.0
                
            # Within budget: go to procurement (simulate with 'done' state and create transfer)
            self._approve_request()
        else:
            # Outside budget: go to COO/CFO approval
            self.state = 'committee_approval'

    def action_cfo_approve(self):
        """CFO approves the request"""
        self.ensure_one()
        if self.state != 'committee_approval' or self.cfo_approved:
            raise ValidationError(_('This request is not in Committee Approval state. Or you have validated the entry.'))
        if not self.env.user.has_group('bn_material_request.menu_group_material_request_cfo'):
            raise AccessError(_('Only the CFO can give this approval.'))
        if not self.cfo_remarks:
            raise ValidationError(_('CFO Remarks are required to approve.'))
        hold = self._shariah_hold_gate()
        if hold:
            return hold
        self.cfo_approved = True
        self._check_committee_approval()
        return True

    def action_coo_approve(self):
        """COO approves the request"""
        self.ensure_one()
        if self.state != 'committee_approval' or self.coo_approved:
            raise ValidationError(_('This request is not in Committee Approval state. Or you have validated the entry.'))
        if not self.env.user.has_group('bn_material_request.menu_group_material_request_coo'):
            raise AccessError(_('Only the COO can give this approval.'))
        if not self.coo_remarks:
            raise ValidationError(_('COO Remarks are required to approve.'))
        hold = self._shariah_hold_gate()
        if hold:
            return hold
        self.coo_approved = True
        self._check_committee_approval()
        return True

    def _check_committee_approval(self):
        """Check if both CFO and COO have approved"""
        if self.cfo_approved and self.coo_approved:
            # Both approved: go to procurement (simulate with 'done' state and create transfer)
            self._approve_request()

    def _approve_request(self):
        """Approved (HOD within budget, or CFO and COO): an internal request
        moves what is available at the source location now; what is short is
        only recorded on its lines (shortage_qty) and shown - a purchaser
        selects the request on a Purchase Request. A purchase-type request is
        to be purchased as a whole."""
        self.ensure_one()
        if self.request_type == 'purchase_request':
            for line in self.line_ids:
                line.shortage_qty = line.quantity
            self.state = 'purchase_request'
        else:
            self._create_internal_transfer()
            self.state = 'pending'

    def _source_quantities(self):
        """{product: quantity free at the source location}: on hand there,
        not reserved by other transfers."""
        self.ensure_one()
        products = self.line_ids.product_id
        if not self.source_location_id:
            return {product: 0.0 for product in products}
        return {product: max(product.with_context(location=self.source_location_id.id).free_qty, 0.0)
                for product in products}

    def _create_transfer_for(self, quantities, origin):
        """One internal transfer from the source to the destination location
        for {line: quantity}. Returns the transfer (empty when nothing)."""
        self.ensure_one()
        moves = [(0, 0, {
            'name': line.product_id.display_name,
            'product_id': line.product_id.id,
            'product_uom': line.product_uom_id.id,
            'product_uom_qty': quantity,
            'location_id': self.source_location_id.id,
            'location_dest_id': self.dest_location_id.id,
            'description_picking': line.description,
        }) for line, quantity in quantities.items() if quantity > 0]
        if not moves:
            return self.env['stock.picking']
        # the Material Request operation type of the source warehouse
        picking_type = self.env['stock.warehouse']._get_program_type('material_request', self.source_location_id)
        picking = self.env['stock.picking'].create({
            'picking_type_id': picking_type.id,
            'location_id': self.source_location_id.id,
            'location_dest_id': self.dest_location_id.id,
            'origin': origin,
            'source_record_ref': '%s,%s' % (self._name, self.id),
            'material_request_id': self.id,
            'move_ids_without_package': moves,
        })
        # reserved at once: the next request sees only what is still free
        picking.action_confirm()
        picking.action_assign()
        return picking

    def _create_internal_transfer(self):
        """Transfer what is available at the source location; record the rest
        as the line's shortage. No Purchase Request and no transfer are created
        for the shortage."""
        self.ensure_one()
        if not self.source_location_id:
            raise ValidationError(_('Please specify a Source Location.'))
        if not self.dest_location_id:
            raise ValidationError(_('Please specify a Destination Location.'))
        if not self.line_ids:
            raise ValidationError(_('No products to transfer.'))
        free = self._source_quantities()
        quantities = {}
        for line in self.line_ids:
            # free is in the product's unit, the line in its own
            available = min(line.quantity, line._to_line_uom(free[line.product_id]))
            quantities[line] = available
            line.shortage_qty = line.quantity - available
        picking = self._create_transfer_for(quantities, self.name)
        if picking:
            self.picking_id = picking
        short = self.line_ids.filtered(lambda l: l.shortage_qty > 0)
        if short:
            self.message_post(body=Markup('%s<ul>%s</ul>') % (
                _('Not enough stock at %s: the shortage is to be purchased (select this request on a Purchase Request).',
                  self.source_location_id.display_name),
                Markup().join(Markup('<li>%s: %s %s</li>') % (
                    line.product_id.display_name, line.shortage_qty, line.product_uom_id.name) for line in short)))
        return picking

    def action_transfer_remaining(self):
        """Transfer what is available now of what was short at approval (the
        purchased goods have arrived at the source location)."""
        self.ensure_one()
        if self.state != 'pending':
            raise ValidationError(_('Only a request waiting for delivery can transfer its remaining products.'))
        quantities = {line: line.remaining_qty for line in self.line_ids if line.remaining_qty > 0}
        # free = self._source_quantities()
        # quantities = {line: min(line.remaining_qty, line._to_line_uom(free[line.product_id]))
        #               for line in self.line_ids if line.remaining_qty > 0}
        # if not any(quantity > 0 for quantity in quantities.values()):
        #     raise ValidationError(_('The remaining products are still not available at %s.',
        #                             self.source_location_id.display_name))
        picking = self._create_transfer_for(quantities, _('%s (remaining)', self.name))
        self.message_post(body=_('Remaining products transferred: %s', picking._get_html_link()))
        return self.action_view_transfers()

    def action_view_transfers(self):
        self.ensure_one()
        return self._open_documents('stock.picking', self.picking_ids, _('Transfers of %s', self.name))

    def _check_delivered(self):
        """Done once every transfer is done and nothing is left to transfer."""
        for request in self.filtered(lambda r: r.state == 'pending'):
            pickings = request.picking_ids | request.shortage_picking_id
            if pickings and all(p.state in ('done', 'cancel') for p in pickings) \
                    and any(p.state == 'done' for p in pickings) and not request.has_remaining:
                request.state = 'done'

    def action_reject(self):
        """Reject the request"""
        self.ensure_one()
        # once approved, the transfer / purchase request carries on
        # (shariah_hold: bn_procurement_workflow, rejected by the CFO)
        if self.state not in ('hod_approval', 'committee_approval', 'shariah_hold'):
            raise ValidationError(_('Only a request waiting for approval can be rejected.'))
        
        if not self.rejection_reason:
            raise ValidationError(_('Please provide a rejection reason.'))
        # who decides at this step rejects (the button shows only to them)
        self._check_decider(_('reject'))

        self.state = 'rejected'
        
        return True

    def action_reset_to_draft(self):
        """Reset to draft state"""
        self.ensure_one()
        if self.state != 'rejected':
            raise ValidationError(_('Only a rejected request can be reset to draft.'))
        
        self.write({
            'state': 'draft',
            'is_in_budget': False,
            'budget_amount': 0.0,
            'cfo_approved': False,
            'coo_approved': False,
            'hod_approved_by': False,
            'hod_approved_date': False,
            'rejection_reason': False,
        })
        
        return True

    def action_view_picking(self):
        """View the created internal transfer"""
        self.ensure_one()
        
        if not self.picking_id:
            raise ValidationError(_('No internal transfer found.'))
        
        return {
            'type': 'ir.actions.act_window',
            'name': _('Internal Transfer'),
            'res_model': 'stock.picking',
            'res_id': self.picking_id.id,
            'view_mode': 'form',
            'target': 'current',
        }
    def action_view_shortage_picking(self):
        """View the created shortage internal transfer"""
        self.ensure_one()
        if not self.shortage_picking_id:
            raise ValidationError(_('No shortage internal transfer found.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Shortage Internal Transfer'),
            'res_model': 'stock.picking',
            'res_id': self.shortage_picking_id.id,
            'view_mode': 'form',
            'target': 'current',
        }  
    def action_view_purchase_request(self):
        """View the created purchase request"""
        self.ensure_one()
        
        if not self.purchase_request_id:
            raise ValidationError(_('No Purchase Request found.'))
        
        return {
            'type': 'ir.actions.act_window',
            'name': _('Purchase Request'),
            'res_model': 'purchase.requisition',
            'res_id': self.purchase_request_id.id,
            'view_mode': 'form',
            'target': 'current',
        }
    
    @api.depends('purchase_requisition_ids')
    def _compute_purchase_requisition_count(self):
        for rec in self:
            # sudo: the requester need not be a purchase user.
            rec.purchase_requisition_count = len(rec.sudo().purchase_requisition_ids)

    def _purchase_orders(self):
        """Confirmed Purchase Orders of all its Purchase Requests (sudo: the
        requester need not be a purchase user)."""
        self.ensure_one()
        return self.env['purchase.order'].sudo().search([
            ('requisition_id', 'in', self.sudo().purchase_requisition_ids.ids), ('state', 'in', ('purchase', 'done'))])

    def _compute_purchase_documents(self):
        for rec in self:
            orders = rec._purchase_orders() if rec.id else self.env['purchase.order']
            rec.purchase_order_count = len(orders)
            rec.purchase_receipt_count = len(orders.picking_ids)
            rec.vendor_bill_count = len(orders.invoice_ids)

    def _open_documents(self, model, records, name):
        return {
            'type': 'ir.actions.act_window', 'name': name, 'res_model': model,
            'view_mode': 'tree,form', 'domain': [('id', 'in', records.ids)],
            'context': {'create': False}, 'target': 'current',
        }

    def action_view_purchase_orders(self):
        return self._open_documents('purchase.order', self._purchase_orders(), _('Purchase Orders of %s', self.name))

    def action_view_purchase_receipts(self):
        return self._open_documents('stock.picking', self._purchase_orders().picking_ids, _('Receipts of %s', self.name))

    def action_view_vendor_bills(self):
        return self._open_documents('account.move', self._purchase_orders().invoice_ids, _('Vendor Bills of %s', self.name))

    def action_view_purchase_requisitions(self):
        """View every Purchase Request made for this request"""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Purchase Requests of %s', self.name),
            'res_model': 'purchase.requisition',
            'view_mode': 'tree,form',
            'domain': [('id', 'in', self.sudo().purchase_requisition_ids.ids)],
            'context': {'create': False},
            'target': 'current',
        }

    def action_view_auto_purchase_request(self):
        """View the auto-created purchase request (due to stock shortage)"""
        self.ensure_one()
        
        if not self.auto_purchase_request_id:
            raise ValidationError(_('No Auto Purchase Request found.'))
        
        return {
            'type': 'ir.actions.act_window',
            'name': _('Auto Purchase Request (Stock Shortage)'),
            'res_model': 'purchase.requisition',
            'res_id': self.auto_purchase_request_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

        


    def _default_program_type(self, user):
        try:
            return self.env['stock.warehouse']._get_program_type('material_request', user=user)
        except UserError:
            return self.env['stock.picking.type']

    def _get_default_source_location(self, user):
        """Get the Stock location from the user's allowed warehouses."""
        if user.scope_warehouse_ids:
            # Take the first allowed warehouse and get its internal stock location
            warehouse = user.scope_warehouse_ids[0]
            if warehouse.lot_stock_id:
                return warehouse.lot_stock_id
                
        # Fallback: the Material Request operation type of the user's warehouse
        picking_type = self._default_program_type(user)
        return picking_type.default_location_src_id if picking_type else False


    def _get_default_dest_location(self, user):
        """Get the user's explicitly Allowed Location."""
        # the first location in the user's scope (allowed + Branch / Zone / City)
        if hasattr(user, 'scope_location_ids') and user.scope_location_ids:
            return user.scope_location_ids[0]
            
        # Fallback: the Material Request operation type of the user's warehouse
        picking_type = self._default_program_type(user)
        return picking_type.default_location_dest_id if picking_type else False

    @api.model
    def default_get(self, fields_list):
        """Auto-populate locations when a new request is opened in the UI."""
        res = super().default_get(fields_list)
        user = self.env.user
        
        if 'source_location_id' in fields_list and not res.get('source_location_id'):
            src_loc = self._get_default_source_location(user)
            if src_loc:
                res['source_location_id'] = src_loc.id

        if 'dest_location_id' in fields_list and not res.get('dest_location_id'):
            dest_loc = self._get_default_dest_location(user)
            if dest_loc:
                res['dest_location_id'] = dest_loc.id
                
        return res

    @api.onchange('user_id')
    def _onchange_user_id_location_defaults(self):
        """Auto-populate locations when the requester changes in the UI."""
        for rec in self:
            user = rec.user_id or self.env.user
            rec.source_location_id = rec._get_default_source_location(user)
            rec.dest_location_id = rec._get_default_dest_location(user)

    @api.model_create_multi
    def create(self, vals_list):
        """Auto-populate locations when created via code or API."""
        for vals in vals_list:
            user = self.env['res.users'].browse(vals.get('user_id') or self.env.uid)
            
            # Auto-fill source location
            if not vals.get('source_location_id'):
                src_loc = self._get_default_source_location(user)
                if src_loc:
                    vals['source_location_id'] = src_loc.id

            # Auto-fill destination location
            if not vals.get('dest_location_id'):
                dest_loc = self._get_default_dest_location(user)
                if dest_loc:
                    vals['dest_location_id'] = dest_loc.id

            # Generate Reference Number
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('material.request') or 'New'
                
        return super().create(vals_list)

    # Add this field with the other remarks fields
    revert_reason = fields.Text('Revert Reason', readonly=True, tracking=True)

    # Add these methods anywhere in the MemberApproval class
    def action_open_revert_wizard(self):
        """Open the wizard to enter the revert reason."""
        self.ensure_one()
        return {
            'name': _('Revert Request'),
            'type': 'ir.actions.act_window',
            'res_model': 'material.request.revert.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_request_id': self.id,
                'default_current_state': self.state,
            }
        }

    # where a request in each step may be sent back to
    _REVERT_TARGETS = {
        'hod_approval': ('draft',),
        'committee_approval': ('draft', 'hod_approval'),
    }

    def _check_can_revert(self, target_state):
        """Only who decides at the current step sends the request back, and
        only to an earlier step."""
        self.ensure_one()
        if target_state not in self._REVERT_TARGETS.get(self.state, ()):
            raise ValidationError(_('A request in "%(state)s" cannot be reverted to "%(target)s".') % {
                'state': dict(self._fields['state'].selection).get(self.state),
                'target': dict(self._fields['state'].selection).get(target_state, target_state)})
        self._check_decider(_('revert'))

    def _check_decider(self, action):
        """Only who decides at the current step: the HOD in HOD Approval, the
        CFO or the COO in Budget Approval, the CFO in Shariah Hold."""
        self.ensure_one()
        if self.env.su or self.env.user.has_group('base.group_system'):
            return
        user = self.env.user
        if self.state == 'hod_approval':
            if not self.is_current_user_hod:
                raise AccessError(_('Only the HOD of the department can %s this request.') % action)
        elif self.state == 'committee_approval':
            if not (user.has_group('bn_material_request.menu_group_material_request_cfo')
                    or user.has_group('bn_material_request.menu_group_material_request_coo')):
                raise AccessError(_('Only the CFO or the COO can %s a request in Budget Approval.') % action)
        elif self.state == 'shariah_hold':
            if not user.has_group('bn_material_request.menu_group_material_request_cfo'):
                raise AccessError(_('Only the CFO can %s a request on Shariah Hold.') % action)

    def action_process_revert(self, reason, target_state):
        """Process the revert action based on the selected target state."""
        self.ensure_one()
        if not (reason or '').strip():
            raise ValidationError(_('You must provide a reason to revert this request.'))
        self._check_can_revert(target_state)
        
        # Update state and reason
        self.write({
            'revert_reason': reason,
            'state': target_state,
        })
        
        # Log it in the chatter for full traceability
        self.message_post(body=_("Request reverted to %(state)s by %(user)s. Reason: %(reason)s") % {
            'state': dict(self._fields['state'].selection).get(target_state), 'user': self.env.user.name, 'reason': reason})

        # Reset approvals based on where it was reverted to
        if target_state == 'draft':
            # Revert to Draft: Wipe everything so the requester can start fresh
            self.write({
                'hod_approved_by': False,
                'hod_approved_date': False,
                'cfo_approved': False,
                'coo_approved': False,
                'cfo_remarks': False,
                'coo_remarks': False,
                'is_in_budget': False,
                'budget_amount': 0.0,
            })
            
        elif target_state == 'hod_approval':
            # Revert to HOD: Wipe HOD, CFO, and COO approvals
            self.write({
                'hod_approved_by': False,
                'hod_approved_date': False,
                'cfo_approved': False,
                'coo_approved': False,
                'cfo_remarks': False,
                'coo_remarks': False,
            })
            
        elif target_state == 'committee_approval':
            # Revert to Committee: Keep HOD approved, but wipe CFO and COO approvals
            self.write({
                'cfo_approved': False,
                'coo_approved': False,
                'cfo_remarks': False,
                'coo_remarks': False,
            })
            
        return True
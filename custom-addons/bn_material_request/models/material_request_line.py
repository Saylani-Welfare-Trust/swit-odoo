from odoo import models, fields, api, _
from odoo.exceptions import ValidationError
from odoo.tools import float_compare


class MemberApprovalLine(models.Model):
    _name = 'material.request.line'
    _inherit = ['line.change.log.mixin']
    _description = 'Member Approval Line'
    _line_log_parent = 'approval_id'
    _line_log_fields = ['product_id', 'quantity', 'description', 'analytic_account_id', 'budget_id']

    budget_id = fields.Many2one(
        'budget.budget',
        string='Budgetary Position',
        help='Budgetary position for this product line.'
    )
    approval_id = fields.Many2one(
        'material.request', string='Approval', required=True, ondelete='cascade'
    )
    product_id = fields.Many2one('product.product', string='Product', required=True)
    # The unit the quantity is asked in (Pcs, Carton, Dozen ...): the product's
    # unit by default, any unit of its category. The transfer, the Purchase
    # Request, the RFQ and the Purchase Order carry it on; stock is moved in the
    # product's unit (Odoo converts).
    product_uom_category_id = fields.Many2one(related='product_id.uom_id.category_id')
    product_uom_id = fields.Many2one(
        'uom.uom', string='Unit', compute='_compute_product_uom_id', store=True, readonly=False,
        precompute=True, domain="[('category_id', '=', product_uom_category_id)]")
    quantity = fields.Float('Quantity', default=1.0, required=True, digits='Product Unit of Measure')
    unit_price = fields.Float(
        'Unit Price', compute='_compute_unit_price', store=True,
        help="The product's price for one unit of the line's unit.")
    subtotal = fields.Float('Subtotal', compute='_compute_subtotal', store=True)
    description = fields.Text('Description')
    allowed_product_category_ids = fields.Many2many(
        related='approval_id.user_id.allowed_product_category_ids',
        readonly=True
    )

    analytic_account_id = fields.Many2one(
        'account.analytic.account',
        string='Analytic Account',
        store=True,
        readonly=False,
        domain=[('plan_id.name', '=', 'Segment')],
    )

    on_hand_qty = fields.Float(
        string='On Hand', compute='_compute_on_hand_qty', compute_sudo=True, digits='Product Unit of Measure',
        help='On hand at the source location.')
    free_qty = fields.Float(
        string='Available', compute='_compute_on_hand_qty', compute_sudo=True, digits='Product Unit of Measure',
        help='On hand at the source location and not reserved by other transfers.')
    live_shortage_qty = fields.Float(
        string='Forecast', compute='_compute_on_hand_qty', compute_sudo=True, digits='Product Unit of Measure',
        help='What is missing at the source location now for the quantity requested.')
    shortage_qty = fields.Float(
        string='Forecast at Approval', readonly=True, copy=False, digits='Product Unit of Measure',
        help='What was not available at the source location at approval: to be purchased.')
    transferred_qty = fields.Float(
        string='On Transfers', compute='_compute_transferred_qty', digits='Product Unit of Measure',
        help='Quantity on the transfers of the request (not cancelled).')
    remaining_qty = fields.Float(
        string='Remaining', compute='_compute_transferred_qty', digits='Product Unit of Measure',
        help='Requested and not on a transfer yet.')
    # The shortage on Purchase Requests: a Purchase Request may take less than
    # the shortage, or a line may be removed from it; what is left stays on the
    # request for a later Purchase Request.
    requisition_line_ids = fields.One2many(
        'purchase.requisition.line', 'material_request_line_id', string='Purchase Request Lines', readonly=True)
    requisitioned_qty = fields.Float(
        string='On Purchase Requests', compute='_compute_requisitioned_qty', compute_sudo=True,
        digits='Product Unit of Measure',
        help='Quantity of the shortage on Purchase Requests that are not cancelled.')
    to_requisition_qty = fields.Float(
        string='Left to Purchase', compute='_compute_requisitioned_qty', compute_sudo=True,
        digits='Product Unit of Measure',
        help='Shortage not on a Purchase Request yet: a later Purchase Request takes it.')

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------
    @api.depends('product_id')
    def _compute_product_uom_id(self):
        for line in self:
            if not line.product_uom_id or line.product_uom_id.category_id != line.product_id.uom_id.category_id:
                line.product_uom_id = line.product_id.uom_id

    @api.depends('product_id.lst_price', 'product_uom_id')
    def _compute_unit_price(self):
        for line in self:
            product = line.product_id
            line.unit_price = product.uom_id._compute_price(product.lst_price, line.product_uom_id) \
                if product and line.product_uom_id else product.lst_price

    @api.constrains('product_id', 'product_uom_id')
    def _check_uom_category(self):
        for line in self.filtered(lambda l: l.product_id and l.product_uom_id):
            if line.product_uom_id.category_id != line.product_id.uom_id.category_id:
                raise ValidationError(_('%(product)s cannot be asked in %(unit)s: choose a unit of the %(category)s '
                                        'category.', product=line.product_id.display_name,
                                        unit=line.product_uom_id.name,
                                        category=line.product_id.uom_id.category_id.name))

    def _to_line_uom(self, quantity):
        """A quantity in the product's unit, in the line's unit."""
        self.ensure_one()
        if not self.product_uom_id or self.product_uom_id == self.product_id.uom_id:
            return quantity
        return self.product_id.uom_id._compute_quantity(quantity, self.product_uom_id, round=False)

    @api.depends('quantity', 'unit_price')
    def _compute_subtotal(self):
        for line in self:
            line.subtotal = line.quantity * line.unit_price

    @api.constrains('product_id', 'approval_id')
    def _check_product_category(self):
        """The requester's Allowed Categories (and their sub-categories), as the picker offers them."""
        for line in self.filtered('product_id'):
            allowed = line.approval_id.user_id.allowed_product_category_ids
            if allowed and not self.env['product.product'].sudo().search_count(
                    [('id', '=', line.product_id.id), ('categ_id', 'child_of', allowed.ids)]):
                raise ValidationError(_("%(product)s is not in the product categories allowed to %(user)s.") % {
                    'product': line.product_id.display_name, 'user': line.approval_id.user_id.display_name})

    @api.constrains('product_id', 'approval_id')
    def _check_unique_product_per_request(self):
        for line in self:
            duplicate = line.approval_id.line_ids.filtered(
                lambda l: l != line and l.product_id and l.product_id == line.product_id)
            if duplicate:
                raise ValidationError(_(
                    "Product '%(product)s' is already added to %(request)s. "
                    "Change the quantity on the existing line instead of adding it again.",
                    product=line.product_id.display_name,
                    request=line.approval_id.name,
                ))

    @api.depends('product_id', 'quantity', 'product_uom_id', 'approval_id.source_location_id')
    def _compute_on_hand_qty(self):
        for line in self:
            location = line.approval_id.source_location_id
            if line.product_id and location:
                # in the line's unit, so they compare with its quantity
                product = line.product_id.with_context(location=location.id)
                line.on_hand_qty = line._to_line_uom(product.qty_available)
                line.free_qty = line._to_line_uom(max(product.free_qty, 0.0))
            else:
                line.on_hand_qty = line.free_qty = 0.0
            line.live_shortage_qty = max(line.quantity - line.free_qty, 0.0)

    @api.depends('approval_id.picking_ids.move_ids.product_uom_qty', 'approval_id.picking_ids.move_ids.state',
                 'approval_id.shortage_picking_id.move_ids.state', 'quantity', 'product_uom_id')
    def _compute_transferred_qty(self):
        for line in self:
            request = line.approval_id
            moves = (request.picking_ids | request.shortage_picking_id).move_ids.filtered(
                lambda m: m.product_id == line.product_id and m.state != 'cancel')
            # product_qty is in the product's unit: back to the line's
            line.transferred_qty = line._to_line_uom(sum(moves.mapped('product_qty')))
            line.remaining_qty = max(line.quantity - line.transferred_qty, 0.0) \
                if request.request_type == 'internal' and request.state in ('pending', 'done') else 0.0

    @api.depends('shortage_qty', 'product_uom_id', 'requisition_line_ids.product_qty',
                 'requisition_line_ids.product_uom_id', 'requisition_line_ids.requisition_id.state')
    def _compute_requisitioned_qty(self):
        for line in self:
            line.requisitioned_qty = line._requisitioned_qty()
            line.to_requisition_qty = line._qty_left_to_requisition()

    def _requisitioned_qty(self, exclude_requisition=None):
        """The quantity of this line on Purchase Requests that are not
        cancelled (in the line's unit), leaving out ``exclude_requisition``."""
        self.ensure_one()
        total = 0.0
        for pr_line in self.sudo().requisition_line_ids:
            requisition = pr_line.requisition_id
            if requisition.state == 'cancel' or (exclude_requisition and requisition in exclude_requisition):
                continue
            qty = pr_line.product_qty
            if pr_line.product_uom_id and self.product_uom_id and pr_line.product_uom_id != self.product_uom_id:
                qty = pr_line.product_uom_id._compute_quantity(qty, self.product_uom_id, round=False)
            total += qty
        return total

    def _qty_left_to_requisition(self, exclude_requisition=None):
        """Shortage not on a Purchase Request (other than ``exclude_requisition``)."""
        self.ensure_one()
        left = self.shortage_qty - self._requisitioned_qty(exclude_requisition)
        rounding = self.product_uom_id.rounding or 0.01
        return left if float_compare(left, 0.0, precision_rounding=rounding) > 0 else 0.0

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @api.model
    def _get_default_budget_for_analytic(self, analytic):
        """Return the currently active budget.budget for an analytic account.

        Uses budget.lines (same model as action_check_budget on
        material.request) so behaviour stays consistent across the flow.
        Returns an empty recordset if nothing is found.
        """
        if not analytic:
            return self.env['budget.budget']
        today = fields.Date.today()
        budget_line = self.env['budget.lines'].search([
            ('analytic_account_id', '=', analytic.id),
            ('date_from', '<=', today),
            ('date_to',   '>=', today),
        ], limit=1)
        return budget_line.budget_id

    # ------------------------------------------------------------------
    # Onchange / create
    # ------------------------------------------------------------------
    @api.onchange('product_id')
    def _onchange_product_id(self):
        """Set analytic account and default budget from product's analytic account."""
        for line in self:
            product = line.product_id
            if product:
                line.analytic_account_id = product.analytic_account_id
                line.budget_id = self._get_default_budget_for_analytic(
                    product.analytic_account_id
                )
            else:
                line.analytic_account_id = False
                line.budget_id = False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if 'product_id' in vals:
                product = self.env['product.product'].browse(vals['product_id'])
                if product and product.analytic_account_id:
                    if not vals.get('analytic_account_id'):
                        vals['analytic_account_id'] = product.analytic_account_id.id
                    if not vals.get('budget_id'):
                        budget = self._get_default_budget_for_analytic(
                            product.analytic_account_id
                        )
                        if budget:
                            vals['budget_id'] = budget.id
        return super().create(vals_list)

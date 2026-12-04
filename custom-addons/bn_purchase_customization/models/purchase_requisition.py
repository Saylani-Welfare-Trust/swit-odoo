from odoo import _, models, fields, api
from odoo.exceptions import ValidationError


# The purchase request steps, added among the purchase_requisition statuses
# (draft, ongoing, in_progress, open, done, cancel) in this order.
PURCHASE_REQUISITION_STATES_ADD = [
    ('draft',),
    ('confirm', 'Confirm'),
    ('ongoing',),
    ('procurement_approval', 'Procurement Manager Approval'),
    ('deferred', 'Deferred / On Hold'),
    ('rfq_sent', 'RFQ Sent'),
    ('vendor_selected', 'Vendor Selected'),
    ('cxo_approved', 'CXO Approved (RFQ)'),
    ('funds_check', 'Funds Availability Check'),
    ('in_progress',),
]
_ADDED_STATES_ONDELETE = {key[0]: 'set default' for key in PURCHASE_REQUISITION_STATES_ADD if len(key) == 2}


class PurchaseRequisitionType(models.Model):
    _inherit = 'purchase.requisition.type'

    is_blanket_order = fields.Boolean(
        'Blanket Order',
        help="Agreements of this type follow Odoo's Blanket Order flow (Draft, Ongoing / Confirmed, "
             "Closed). The other types follow the Purchase Request steps (Confirm, Procurement Manager "
             "Approval, RFQs, CXO, funds).")

    @api.model
    def _setup_agreement_types(self):
        """Run at module update. Odoo's own Blanket Order type is marked as
        such (unless a type is marked already), and a Purchase Request type is
        made when there is none."""
        Type = self.sudo().with_context(active_test=False)
        if not Type.search_count([('is_blanket_order', '=', True)]):
            blanket = self.env.ref('purchase_requisition.type_single', raise_if_not_found=False)
            if not blanket or blanket.with_context(lang='en_US').name == 'Purchase Request':
                blanket = Type.with_context(lang='en_US').search([('name', '=', 'Blanket Order')])
            blanket.sudo().is_blanket_order = True
        if not Type.search_count([('is_blanket_order', '=', False)]):
            Type.create({'name': 'Purchase Request', 'sequence': 0, 'exclusive': 'multiple',
                         'line_copy': 'copy', 'quantity_copy': 'copy'})

    @api.model
    def _purchase_request_type(self):
        """The type a new purchase request takes: 'Purchase Request' if there
        is one, else the first type that is not a Blanket Order."""
        types = self.with_context(lang='en_US').search([('is_blanket_order', '=', False)])
        return types.filtered(lambda t: t.name == 'Purchase Request')[:1] or types[:1]


class PurchaseRequisition(models.Model):
    _inherit = 'purchase.requisition'

    def _default_type_id(self):
        return self.env['purchase.requisition.type']._purchase_request_type() \
            or self.env['purchase.requisition.type'].search([], limit=1)

    # New makes a Purchase Request; a Blanket Order is chosen on purpose
    type_id = fields.Many2one(default=_default_type_id)
    is_blanket_order = fields.Boolean(related='type_id.is_blanket_order')


    state = fields.Selection(selection_add=PURCHASE_REQUISITION_STATES_ADD, ondelete=_ADDED_STATES_ONDELETE)
    state_blanket_order = fields.Selection(selection_add=PURCHASE_REQUISITION_STATES_ADD)


    def _assign_reference_number(self):
        """Give the requisition its number, if it has none yet: the Purchase
        Request sequence for a Purchase Request, otherwise the one
        action_in_progress() takes."""
        for requisition in self.filtered(lambda r: r.name == 'New'):
            code = 'purchase.requisition.blanket.order' if requisition._is_blanket_order() \
                else 'purchase_request_sequence'
            requisition.name = self.env['ir.sequence'].with_company(requisition.company_id).next_by_code(code)

    def action_in_progress(self):
        self._assign_reference_number()

        super(PurchaseRequisition, self).action_in_progress()

    def _is_blanket_order(self):
        """A Blanket Order (its agreement type is marked Blanket Order): it
        follows Odoo's own flow - Draft, Confirm, Ongoing / Confirmed, Closed -
        not the Purchase Request steps."""
        self.ensure_one()
        return self.type_id.is_blanket_order

    def _check_not_blanket_order(self, action):
        for requisition in self:
            if requisition._is_blanket_order():
                raise ValidationError(_('%(action)s is a Purchase Request step: %(name)s is a Blanket Order, '
                                        'confirmed with Confirm and closed with Close.',
                                        action=action, name=requisition.name))

    def action_confirm(self):
        blankets = self.filtered(lambda r: r._is_blanket_order())
        if blankets:
            # a Blanket Order has no Purchase Request confirmation: Odoo's Confirm
            for blanket in blankets:
                blanket.action_in_progress()
            if not self - blankets:
                return True
            self = self - blankets
        if not self.env.su and not self.env.user.has_group('bn_purchase_customization.purchase_request_confirm_group'):
            raise ValidationError('You are not allowed to confirm a Purchase Request.')
        for requisition in self:
            if requisition.state != 'draft':
                raise ValidationError('Only a Draft request can be confirmed.')
        self._assign_reference_number()
        self.write({'state': 'confirm'})

    @api.model
    def _move_from_removed_states(self):
        """Requests left in a state that no longer exists (HOD Approval, Member
        Approval) are moved back to Confirm, the step they came from. Run at
        module update."""
        # sudo: run at module update.
        self.sudo().search([('state', 'in', ('hod_approval', 'mem_approval'))]).with_context(
            tracking_disable=True).write({'state': 'confirm'})
        
class PurchaseRequisitionLine(models.Model):
    _inherit = 'purchase.requisition.line'

    on_hand_qty = fields.Float(
        string='On Hand', compute='_compute_on_hand_qty', compute_sudo=True, digits='Product Unit of Measure',
        help="On hand in the warehouse the request receives in (its Operation Type's), else company-wide.")

    @api.depends('product_id')
    def _compute_on_hand_qty(self):
        for line in self:
            # the Operation Type comes with purchase_requisition_stock
            requisition = line.requisition_id
            warehouse = requisition.picking_type_id.warehouse_id if 'picking_type_id' in requisition._fields \
                else False
            product = line.product_id.sudo()
            if warehouse:
                product = product.with_context(warehouse=warehouse.id)
            line.on_hand_qty = product.qty_available if line.product_id else 0.0
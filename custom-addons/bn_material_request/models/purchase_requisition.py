# -*- coding: utf-8 -*-

from collections import defaultdict

from markupsafe import Markup

from odoo import models, fields, api, _
from odoo.exceptions import ValidationError
from odoo.tools import float_compare


class PurchaseRequisition(models.Model):
    _inherit = 'purchase.requisition'

    # The Material Requests whose shortage this Purchase Request buys: only
    # approved requests with a shortage, on no other open Purchase Request.
    # Their shortage lines come with them (and go when they are removed).
    material_request_ids = fields.Many2many(
        'material.request', 'purchase_requisition_material_request_rel', 'requisition_id', 'material_request_id',
        string='Material Requests', copy=False, tracking=True,
        domain="[('has_shortage', '=', True), ('state', 'in', ('pending', 'purchase_request')), "
               "('is_requisition_free', '=', True)]",
        help='Approved Material Requests with a shortage. Their shortage lines are added to this request, '
             'and removed with them.')
    # The first of them: what the department, the PO approver and the links
    # of a single-request Purchase Request read.
    material_request_id = fields.Many2one(
        'material.request', string='Source Material Request', compute='_compute_material_request_id',
        store=True, readonly=True, index=True)
    material_request_count = fields.Integer(compute='_compute_material_request_count')
    # Where the request comes from: the departments of its Material Requests
    department_ids = fields.Many2many(
        'hr.department', 'purchase_requisition_department_rel', 'requisition_id', 'department_id',
        string='Departments', compute='_compute_department_ids', store=True, compute_sudo=True,
        help='The departments of its Material Requests: where the request comes from.')

    @api.depends('material_request_ids.department_id')
    def _compute_department_ids(self):
        for requisition in self:
            requisition.department_ids = requisition.material_request_ids._origin.department_id

    @api.depends('material_request_ids')
    def _compute_material_request_id(self):
        for requisition in self:
            # _origin: in the form (onchange) the requests are new records
            requisition.material_request_id = requisition.material_request_ids._origin.sorted('id')[:1]

    @api.depends('material_request_ids')
    def _compute_material_request_count(self):
        for requisition in self:
            requisition.material_request_count = len(requisition.material_request_ids)

    # ── lines of the selected Material Requests ───────────────────────────
    # A Material Request line's shortage may be split over Purchase Requests:
    # a Purchase Request takes what is left of it (its quantity may be lowered,
    # or the line removed, and the rest stays on the Material Request for a
    # later Purchase Request).
    def _material_request_line_vals(self, request_lines):
        """Lines for what is left of ``request_lines`` (on no other open
        Purchase Request than this one)."""
        exclude = self._origin if self else None
        vals_list = []
        for line in request_lines.sudo():
            qty = line._qty_left_to_requisition(exclude_requisition=exclude)
            if qty > 0:
                vals_list.append({
                    'product_id': line.product_id.id,
                    'product_uom_id': line.product_uom_id.id,
                    'product_qty': qty,
                    'product_description_variants': line.description or False,
                    'material_request_line_id': line.id,
                })
        return vals_list

    @api.onchange('material_request_ids')
    def _onchange_material_request_ids(self):
        """Selected: what is left of its shortage lines is added. Removed: its
        lines go. A request already on the form keeps its lines as they are
        (a line removed by hand is not added back)."""
        requests = self.material_request_ids._origin
        dropped = self.line_ids.filtered(
            lambda l: l.material_request_line_id and l.material_request_line_id.approval_id not in requests)
        lines = self.line_ids - dropped
        # sudo: the purchaser need not see the request's lines by their own rules
        added = requests - lines.sudo().material_request_line_id.approval_id
        for vals in self._material_request_line_vals(added.sudo().line_ids):
            lines |= lines.new(vals)
        self.line_ids = lines

    def _sync_material_request_lines(self, added=None):
        """Server side (whatever the client sent): the lines of removed requests
        are gone; a request just added has what is left of its shortage, once.
        ``added``: the requests added by this write (all on create)."""
        Line = self.env['purchase.requisition.line']
        for requisition in self:
            requests = requisition.material_request_ids
            lines = requisition.line_ids
            gone = lines.filtered(lambda l: l.material_request_line_id
                                  and l.material_request_line_id.approval_id not in requests)
            if gone:
                gone.unlink()
            lines -= gone
            new_requests = requests & added if added is not None else requests
            present = lines.material_request_line_id
            missing = new_requests.sudo().line_ids.filtered(lambda l: l not in present)
            # A client that did not send a line's link (an older form) sent the
            # line as a plain product line: link it instead of adding the
            # product a second time.
            unlinked = lines.filtered(lambda l: not l.material_request_line_id and not l.locked_qty)
            for request_line in missing:
                match = unlinked.filtered(lambda l: l.product_id == request_line.product_id
                                          and l.product_uom_id == request_line.product_uom_id)[:1]
                if match:
                    match.material_request_line_id = request_line
                    unlinked -= match
                    missing -= request_line
            vals = requisition._material_request_line_vals(missing)
            if vals:
                Line.create([dict(v, requisition_id=requisition.id) for v in vals])

    def _check_material_requests(self, added=None):
        """Only approved requests with a shortage, with some of it left to
        purchase; chosen while the Purchase Request is a draft. ``added``: the
        requests just added (all on create)."""
        for requisition in self.filtered(lambda r: r.state != 'cancel'):
            requests = requisition.material_request_ids
            if added is not None:
                requests &= added
            for request in requests.sudo():
                if not request.has_shortage or request.state not in ('pending', 'purchase_request', 'done'):
                    raise ValidationError(_('%s has no shortage to purchase (only approved requests with a '
                                            'shortage are selected).', request.name))
                if not request.line_ids.filtered(lambda l: l._qty_left_to_requisition(requisition) > 0) \
                        and not (requisition.line_ids.material_request_line_id & request.line_ids):
                    others = request.purchase_requisition_ids.filtered(
                        lambda r: r != requisition and r.state != 'cancel')
                    raise ValidationError(_('The whole shortage of %(request)s is already on Purchase Request '
                                            '%(pr)s: nothing is left to purchase.',
                                            request=request.name, pr=', '.join(others.mapped('name'))))

    @api.model_create_multi
    def create(self, vals_list):
        requisitions = super().create(vals_list)
        with_requests = requisitions.filtered('material_request_ids')
        with_requests._sync_material_request_lines()
        with_requests._check_material_requests()
        return requisitions

    def write(self, vals):
        if 'material_request_ids' not in vals:
            return super().write(vals)
        for requisition in self:
            if requisition.state != 'draft':
                raise ValidationError(_('The Material Requests of %s are chosen while it is a draft.',
                                        requisition.name))
        before = {requisition.id: requisition.material_request_ids for requisition in self}
        res = super().write(vals)
        for requisition in self:
            added = requisition.material_request_ids - before[requisition.id]
            requisition._sync_material_request_lines(added)
            requisition._check_material_requests(added)
        return res

    def action_view_material_requests(self):
        """The Material Requests of this request"""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Material Requests of %s', self.name),
            'res_model': 'material.request', 'view_mode': 'tree,form',
            'domain': [('id', 'in', self.material_request_ids.ids)], 'context': {'create': False},
        }

    def _can_create_rfqs(self):
        """Whether RFQs can be created on this Purchase Request now (the vendor
        selection wizard checks it). Base flow: an open request; the procurement
        workflow (bn_procurement_workflow) has its own states."""
        self.ensure_one()
        return self.state in ('in_progress', 'open')

    def action_create_multi_vendor_rfqs(self):
        """Open wizard to create RFQs (Purchase Orders) for multiple vendors"""
        self.ensure_one()
        if not self.line_ids:
            raise ValidationError(_('Please add product lines before creating RFQs for vendors.'))
        if all(line.is_locked for line in self.line_ids):
            raise ValidationError(_('Every product of %s is already on an RFQ: there is nothing left to order.',
                                    self.name or self.display_name))

        return {
            'type': 'ir.actions.act_window',
            'name': _('Select Vendors for RFQs'),
            'res_model': 'vendor.selection.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_source_requisition_id': self.id,
            },
        }
    deleted_line_count = fields.Integer(
        string='Deleted Lines', compute='_compute_deleted_line_count',
        help='How many of this Purchase Request\'s lines were deleted, and by whom - see the deletion log.')

    def _compute_deleted_line_count(self):
        # sudo: the deletion log is a log, not something the requester's own
        # access rights on purchase.requisition.line should gate.
        groups = self.env['purchase.requisition.line.deletion.log'].sudo().read_group(
            [('requisition_id', 'in', self.ids)], ['requisition_id'], ['requisition_id'])
        count_by_requisition = {
            group['requisition_id'][0]: group['requisition_id_count']
            for group in groups if group['requisition_id']
        }
        for requisition in self:
            requisition.deleted_line_count = count_by_requisition.get(requisition.id, 0)

    def action_view_deleted_lines(self):
        """View the deletion log entries for this Purchase Request's lines"""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Deleted Lines of %s', self.name),
            'res_model': 'purchase.requisition.line.deletion.log',
            'view_mode': 'tree,form',
            'domain': [('requisition_id', '=', self.id)],
            'context': {'create': False},
            'target': 'current',
        }

    def _get_all_rfqs(self):
        """Its RFQs / Purchase Orders: its own, and the consolidated ones it contributed lines to."""
        self.ensure_one()
        return self.purchase_ids | self.env['purchase.order'].search([('requisition_ids', 'in', self.id)])

    def _release_quantities_not_on_rfqs(self):
        """A line whose product is on none of the request's RFQs that is not
        cancelled is held by none: all of its locked quantity is available
        again. This catches what the RFQ batches (purchase.requisition.line.lock)
        do not record - RFQs created before they were. Returns
        {requisition: [(line, quantity released)]}."""
        # sudo: the lines are given back whoever cancels the RFQ
        Lock = self.env['purchase.requisition.line.lock'].sudo()
        released = defaultdict(list)
        for requisition in self.sudo().filtered(lambda r: r.state != 'cancel'):
            rfqs = requisition._get_all_rfqs()
            live_products = rfqs.filtered(lambda rfq: rfq.state != 'cancel').order_line.product_id
            for line in requisition.line_ids.filtered(
                    lambda l: l.locked_qty and l.product_id not in live_products):
                quantity = line.locked_qty
                locks = Lock.search([('requisition_line_id', '=', line.id)])
                # left over: their RFQs are gone
                locks.filtered(lambda lock: not lock.released).unlink()
                # recorded as a released batch of the cancelled RFQs nothing records
                # yet, so that setting one back to draft takes the quantity again
                Lock.create({
                    'requisition_line_id': line.id,
                    'quantity': quantity,
                    'order_ids': [(6, 0, (rfqs.filtered(
                        lambda rfq: line.product_id in rfq.order_line.product_id) - locks.order_ids).ids)],
                    'released': True,
                })
                line._unlock_quantity(quantity)
                released[requisition].append((line, quantity))
        return released

    @api.model
    def _backfill_release_cancelled_rfq_quantities(self):
        """Run on upgrade: give back what RFQs cancelled before cancelling
        released quantities kept locked on their Purchase Requests."""
        requisitions = self.sudo().search([('state', '!=', 'cancel'), ('line_ids.locked_qty', '>', 0)])
        for requisition, lines in requisitions._release_quantities_not_on_rfqs().items():
            requisition._post_released_quantities(lines, _('Its RFQs are cancelled'))

    def _post_released_quantities(self, lines, reason):
        """Say on the request which quantities are available again. ``lines``:
        [(line, quantity)]."""
        self.ensure_one()
        self.message_post(body=Markup('%s<ul>%s</ul>') % (
            _('%s - available again to send out on a new RFQ:') % reason,
            Markup().join(Markup('<li>%s: %s %s</li>') % (
                line.product_id.display_name, quantity, line.product_uom_id.name or '')
                for line, quantity in lines)))

    def _close_if_fully_locked(self):
        """Move a requisition to 'done' (Closed) once every one of its lines
        has been fully locked by the consolidated-RFQ process. Called after
        VendorSelectionWizard.action_create_rfqs locks whatever it consumed."""
        for requisition in self:
            if requisition.state in ('done', 'cancel'):
                continue
            if requisition.line_ids and all(line.is_locked for line in requisition.line_ids):
                requisition.state = 'done'



class PurchaseRequisitionLine(models.Model):
    _name = 'purchase.requisition.line'
    _inherit = ['purchase.requisition.line', 'line.change.log.mixin']
    _line_log_parent = 'requisition_id'
    _line_log_fields = ['product_id', 'product_qty', 'product_uom_id', 'product_description_variants']

    # the Material Request line whose shortage this line buys
    material_request_line_id = fields.Many2one(
        'material.request.line', string='Material Request Line', readonly=True, copy=False, index=True,
        ondelete='set null')
    material_request_ref_id = fields.Many2one(
        related='material_request_line_id.approval_id', string='Material Request')

    # Set by VendorSelectionWizard.action_create_rfqs once a quantity of this
    # line has gone out on a consolidated RFQ. A line can be locked a little
    # at a time across several runs (locked_qty keeps the running total); once
    # locked_qty reaches product_qty the line itself is marked is_locked and
    # can never be picked again, while whatever quantity was not yet consumed
    # stays free for a future run.
    locked_qty = fields.Float(
        string='Locked Quantity', default=0.0, copy=False,
        help='Quantity of this line already sent out on a consolidated RFQ. '
             'Grows every time the Vendor Selection Wizard consumes part of this line.')
    is_locked = fields.Boolean(
        string='Fully Locked', default=False, copy=False,
        help='True once the full quantity of this line has been sent out on a '
             'consolidated RFQ. A fully locked line cannot be selected again.')
    remaining_qty = fields.Float(
        string='Remaining Qty', compute='_compute_remaining_qty',
        help='product_qty minus what has already been locked for a consolidated RFQ. '
             'What is still available for a future Vendor Selection Wizard run.')

    @api.depends('product_qty', 'locked_qty')
    def _compute_remaining_qty(self):
        for line in self:
            line.remaining_qty = max(line.product_qty - line.locked_qty, 0.0)

    def _lock_quantity(self, qty, orders=None):
        """Consume ``qty`` of this line's remaining quantity for a
        consolidated RFQ, and lock the line once nothing is left on it.
        ``orders``: the RFQs it goes out on (one per vendor, for the same
        quantity) - it comes back to the line once they are all cancelled."""
        self.ensure_one()
        uom = self.product_id.uom_id
        self.locked_qty += qty
        if float_compare(self.locked_qty, self.product_qty, precision_rounding=uom.rounding or 0.01) >= 0:
            self.locked_qty = self.product_qty
            self.is_locked = True
        if orders:
            # sudo: a record of the process, whoever runs it
            self.env['purchase.requisition.line.lock'].sudo().create({
                'requisition_line_id': self.id,
                'quantity': qty,
                'order_ids': [(6, 0, orders.ids)],
            })

    def _unlock_quantity(self, qty):
        """Give ``qty`` back to this line's remaining quantity: the RFQs it
        went out on are cancelled, so it can go out on a new RFQ."""
        self.ensure_one()
        uom = self.product_id.uom_id
        self.locked_qty = max(self.locked_qty - qty, 0.0)
        self.is_locked = float_compare(
            self.locked_qty, self.product_qty, precision_rounding=uom.rounding or 0.01) >= 0

    def unlink(self):
        """Log who deleted this line, and what it was, before it is gone for
        good - a deleted purchase.requisition.line leaves nothing else behind
        to say who removed it or when."""
        log_vals = [{
            'requisition_id': line.requisition_id.id,
            'requisition_name': line.requisition_id.name,
            'product_id': line.product_id.id,
            'product_uom_id': line.product_uom_id.id,
            'quantity': line.product_qty,
            'locked_qty': line.locked_qty,
            'description': line.product_description_variants,
            'deleted_by': self.env.uid,
            'deleted_date': fields.Datetime.now(),
        } for line in self]
        result = super().unlink()
        if log_vals:
            # sudo: whoever may delete a PR line need not have access to the log model.
            self.env['purchase.requisition.line.deletion.log'].sudo().create(log_vals)
        return result


class PurchaseRequisitionLineLock(models.Model):
    """A quantity of a Purchase Request line sent out on one batch of RFQs -
    one Vendor Selection Wizard run, an RFQ per vendor quoting for that same
    quantity. Once every RFQ of the batch is cancelled the quantity goes back
    to the line (released); it is taken again if one of them is set back to
    draft."""
    _name = 'purchase.requisition.line.lock'
    _description = 'Purchase Request Line Quantity on RFQs'

    requisition_line_id = fields.Many2one(
        'purchase.requisition.line', string='Purchase Request Line',
        required=True, ondelete='cascade', index=True)
    requisition_id = fields.Many2one(related='requisition_line_id.requisition_id', string='Purchase Request')
    quantity = fields.Float(string='Quantity', required=True,
                            help='What the batch holds of the line now: the largest quantity still on one of its '
                                 'RFQs that is not cancelled (they quote for the same quantity).')
    requested_qty = fields.Float(
        string='Quantity Sent Out',
        help='What the batch took when its RFQs were created: the most it can hold again '
             'if an RFQ\'s quantity is lowered and raised back.')
    order_ids = fields.Many2many(
        'purchase.order', 'purchase_requisition_line_lock_order_rel', 'lock_id', 'order_id', string='RFQs')
    released = fields.Boolean(
        string='Released', default=False,
        help='Every RFQ of the batch is cancelled: the quantity is back on the Purchase Request line.')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.setdefault('requested_qty', vals.get('quantity', 0.0))
        return super().create(vals_list)

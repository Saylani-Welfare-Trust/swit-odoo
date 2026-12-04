from collections import defaultdict

from markupsafe import Markup

from odoo import models, fields, api, _
from odoo.exceptions import ValidationError
from odoo.tools import float_compare, float_is_zero


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    bulk_price_state = fields.Selection([
        ('draft', 'Draft'),
        ('price_update', 'Price Updated'),
        ('confirmed', 'Confirmed'),
    ], string='Bulk Price Entry Status', default='draft', copy=False, tracking=True)

    material_request_id = fields.Many2one(
        related='requisition_id.material_request_id',
        string='Source Material Request',
        store=True,
        readonly=True,
        help='Material Request that originally triggered this RFQ, via its Purchase Requisition.'
    )

    # Tag back to EVERY Purchase Request that contributed a line when this RFQ
    # was created as a consolidated RFQ by the Vendor Selection Wizard (one PR
    # line can come from a different Purchase Request than requisition_id,
    # once lines from several PRs for the same product are merged together).
    requisition_ids = fields.Many2many(
        'purchase.requisition', 'purchase_order_requisition_rel', 'order_id', 'requisition_id',
        string='Source Purchase Requests', copy=False,
        help='Every Purchase Request whose line(s) were consolidated into this RFQ '
             'by the Vendor Selection Wizard.')
    requisition_tag_count = fields.Integer(
        string='Source Purchase Request Count', compute='_compute_requisition_tag_count')

    @api.depends('requisition_ids')
    def _compute_requisition_tag_count(self):
        for order in self:
            order.requisition_tag_count = len(order.requisition_ids)

    def action_view_tagged_requisitions(self):
        """View every Purchase Request tagged on this consolidated RFQ"""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': ('Source Purchase Requests of %s') % self.name,
            'res_model': 'purchase.requisition',
            'view_mode': 'tree,form',
            'domain': [('id', 'in', self.requisition_ids.ids)],
            'context': {'create': False},
            'target': 'current',
        }

    # ------------------------------------------------------------------
    # Purchase Request quantities taken by the RFQs
    # ------------------------------------------------------------------
    def button_cancel(self):
        res = super().button_cancel()
        self._release_requisition_quantities()
        return res

    def button_draft(self):
        self._retake_requisition_quantities()
        return super().button_draft()

    def _release_requisition_quantities(self):
        """Once every RFQ of a batch is cancelled, the Purchase Request lines get
        back the quantity it had taken, to send out on a new RFQ. While one RFQ
        of the batch is still open - another vendor's quote, or the winning one
        once the others are cancelled - the quantity stays taken."""
        # sudo: the lines are given back whoever cancels the RFQ
        locks = self.env['purchase.requisition.line.lock'].sudo().search([
            ('order_ids', 'in', self.ids), ('released', '=', False)])
        locks = locks.filtered(lambda lock: all(order.state == 'cancel' for order in lock.order_ids))
        items = defaultdict(list)
        for lock in locks:
            lock.requisition_line_id._unlock_quantity(lock.quantity)
            items[lock.requisition_id].append((lock.requisition_line_id, lock.quantity))
        locks.released = True
        # RFQs created before their batches were recorded
        requisitions = self.sudo().requisition_id | self.sudo().requisition_ids
        for requisition, lines in requisitions._release_quantities_not_on_rfqs().items():
            items[requisition] += lines
        cancelled = self.filtered(lambda order: order.state == 'cancel')
        reason = _('RFQ(s) %s cancelled') % ', '.join(
            '%s (%s)' % (order.name, order.partner_id.name) for order in cancelled)
        for requisition, lines in items.items():
            requisition._post_released_quantities(lines, reason)

    def _sync_requisition_locks(self):
        """The quantity a Purchase Request line keeps on a batch of RFQs follows
        the RFQs: lowered on them (10 sent out, 1 kept on each vendor's RFQ),
        the rest goes back to the request for a new RFQ; raised again, it is
        taken back, up to what the batch took and what the request still has.
        The batch holds the largest quantity left on one of its RFQs that is
        not cancelled: its vendors quote for the same quantity."""
        # sudo: the request is kept in step whoever edits the RFQ
        Lock = self.env['purchase.requisition.line.lock'].sudo()
        orders = Lock.search([('order_ids', 'in', self.ids), ('released', '=', False)]).order_ids
        if not orders:
            return
        locks = Lock.search([('order_ids', 'in', orders.ids), ('released', '=', False)])
        # what each RFQ gives each batch: its quantity of the product, shared
        # out over the batches on it (consolidated RFQs), oldest first
        held = defaultdict(float)
        for order in orders.filtered(lambda o: o.state != 'cancel'):
            order_locks = locks.filtered(lambda lock: order in lock.order_ids)
            for product in order_locks.requisition_line_id.product_id:
                uom = product.uom_id
                left = sum(line.product_uom._compute_quantity(line.product_qty, uom)
                           for line in order.order_line.filtered(lambda l: l.product_id == product))
                for lock in order_locks.filtered(
                        lambda lock: lock.requisition_line_id.product_id == product).sorted('id'):
                    line_uom = lock.requisition_line_id.product_uom_id or uom
                    take = min(line_uom._compute_quantity(lock.requested_qty, uom), max(left, 0.0))
                    left -= take
                    held[lock.id, order.id] = uom._compute_quantity(take, line_uom)
        changes = defaultdict(list)
        for lock in locks:
            live = lock.order_ids.filtered(lambda o: o.state != 'cancel')
            if not live:
                continue  # every RFQ cancelled: given back by _release_requisition_quantities
            line = lock.requisition_line_id
            rounding = (line.product_uom_id or line.product_id.uom_id).rounding or 0.01
            quantity = min(max(held[lock.id, order.id] for order in live), lock.requested_qty)
            delta = quantity - lock.quantity
            if float_is_zero(delta, precision_rounding=rounding):
                continue
            if delta < 0:
                line._unlock_quantity(-delta)
            else:
                if float_compare(delta, line.remaining_qty, precision_rounding=rounding) > 0:
                    raise ValidationError(_(
                        '%(product)s of Purchase Request %(request)s cannot be raised to %(quantity)s on '
                        'this RFQ: only %(remaining)s is left on the request (the rest is on other RFQs).') % {
                            'product': line.product_id.display_name, 'request': line.requisition_id.name,
                            'quantity': quantity, 'remaining': line.remaining_qty})
                line._lock_quantity(delta)
            lock.quantity = quantity
            changes[line.requisition_id].append((line, quantity, lock))
        for requisition, items in changes.items():
            requisition.message_post(body=Markup('%s<ul>%s</ul>') % (
                _('Quantities on RFQs changed - what the request keeps on them, and what is left to order:'),
                Markup().join(Markup('<li>%s: %s %s on %s, %s left</li>') % (
                    line.product_id.display_name, quantity, line.product_uom_id.name or '',
                    ', '.join(lock.order_ids.mapped('name')), line.remaining_qty)
                    for line, quantity, lock in items)))

    def _retake_requisition_quantities(self):
        """A cancelled RFQ set back to draft takes back the quantity its batch
        had given back - refused if it has gone out on another RFQ since."""
        locks = self.env['purchase.requisition.line.lock'].sudo().search([
            ('order_ids', 'in', self.filtered(lambda order: order.state == 'cancel').ids),
            ('released', '=', True)])
        for lock in locks:
            line = lock.requisition_line_id
            uom = line.product_id.uom_id
            if float_compare(lock.quantity, line.remaining_qty, precision_rounding=uom.rounding or 0.01) > 0:
                raise ValidationError(_(
                    'This RFQ cannot be set back to draft: %(product)s of Purchase Request %(request)s '
                    'has been sent out on another RFQ since it was cancelled (%(remaining)s left, '
                    '%(quantity)s needed).') % {
                        'product': line.product_id.display_name, 'request': line.requisition_id.name,
                        'remaining': line.remaining_qty, 'quantity': lock.quantity})
            line._lock_quantity(lock.quantity)
        locks.released = False


class PurchaseOrderLine(models.Model):
    _name = 'purchase.order.line'
    _inherit = ['purchase.order.line', 'line.change.log.mixin']
    _line_log_parent = 'order_id'
    _line_log_fields = ['product_id', 'name', 'product_qty', 'product_uom', 'price_unit', 'discount', 'taxes_id']

    def _line_log_ignored(self, field_name):
        # Odoo itself already logs a quantity change on a confirmed Purchase Order.
        return field_name == 'product_qty' and self.order_id.state == 'purchase'

    # the Purchase Request keeps on RFQs what they really hold (_sync_requisition_locks)
    _LOCK_FIELDS = {'product_id', 'product_qty', 'product_uom'}

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.order_id._sync_requisition_locks()
        return lines

    def write(self, vals):
        result = super().write(vals)
        if self._LOCK_FIELDS & set(vals):
            self.order_id._sync_requisition_locks()
        return result

    def unlink(self):
        orders = self.order_id
        result = super().unlink()
        orders.exists()._sync_requisition_locks()
        return result

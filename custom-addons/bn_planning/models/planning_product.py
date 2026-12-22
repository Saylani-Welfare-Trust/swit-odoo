"""The product lines of a plan.

A Location Plan has one line per product: what the location used on average
in its last periods (Avg. Used), the quantity it requests, the quantity
approved for it (its share of the HOD's figure) and what was transferred to
it. A Consolidated Plan has one line per
product too: the sum of its location plans, and the HOD's approved quantity.
"""
import math

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare, float_is_zero, float_round

HOD = 'bn_planning.group_planning_hod'
# what the system writes (trend, shares); never typed by a planner
SYSTEM_FIELDS = {'used_qty', 'suggested_qty', 'consolidated_line_id', 'requested_edited', 'from_trend'}
SUMMED = ('used_qty', 'suggested_qty', 'requested_qty')


def share_out(total, weights, rounding):
    """Split ``total`` over ``weights`` in proportion, in steps of
    ``rounding`` (1 for Pcs): rounded down, the steps left go to the largest
    remainders (then the largest weight, then the first), so the shares add
    up to ``total`` exactly. No weight at all: equal shares."""
    if not weights:
        return []
    steps = int(round(total / rounding)) if rounding else 0
    weight_sum = sum(weights)
    if weight_sum <= 0:
        weights = [1.0] * len(weights)
        weight_sum = float(len(weights))
    exact = [steps * w / weight_sum for w in weights]
    shares = [math.floor(e + 1e-9) for e in exact]
    left = steps - sum(shares)
    order = sorted(range(len(weights)), key=lambda i: (-(exact[i] - shares[i]), -weights[i], i))
    for i in order[:max(left, 0)]:
        shares[i] += 1
    return [s * rounding for s in shares]


class PlanningProduct(models.Model):
    _name = 'monthly.planning.product'
    _description = 'Plan Product Line'
    _order = 'plan_id, sequence, id'

    plan_id = fields.Many2one('monthly.planning', string='Plan', required=True, ondelete='cascade', index=True)
    plan_kind = fields.Selection(related='plan_id.plan_kind', store=True)
    plan_state = fields.Selection(related='plan_id.state', string='Plan Status')
    node_id = fields.Many2one(related='plan_id.node_id', store=True, index=True, string='Branch / Site')
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one('product.product', string='Product', required=True, index=True,
                                 domain="[('type', 'in', ('product', 'consu'))]")
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')

    # ── trend (written when the plan is filled or refreshed) ──────────────
    used_qty = fields.Float('Avg. Used', digits='Product Unit of Measure', readonly=True,
                            compute='_compute_from_locations', store=True, recursive=True,
                            help='The average quantity the location used per period over its last periods of '
                                 'the same length (given out or consumed, less returns).')
    on_hand_qty = fields.Float('On Hand', digits='Product Unit of Measure', compute='_compute_on_hand_qty',
                               compute_sudo=True,
                               help='Location plan: on hand at its location. Consolidated plan: at its source.')
    suggested_qty = fields.Float('Suggested', digits='Product Unit of Measure', readonly=True,
                                 compute='_compute_from_locations', store=True, recursive=True,
                                 help='Avg. Used (+/- the adjustment of the Planning Setup) − On Hand when the plan was '
                                      'filled, never below 0, rounded up.')

    # ── what is asked, approved, transferred ──────────────────────────────
    requested_qty = fields.Float('Requested Qty', digits='Product Unit of Measure',
                                 compute='_compute_from_locations', store=True, recursive=True, readonly=False,
                                 help='Location plan: typed by the location (starts at Suggested). '
                                      'Consolidated plan: the sum of its location plans.')
    requested_edited = fields.Boolean(readonly=True, copy=False,
                                      help='Typed by the user: a refresh keeps it.')
    from_trend = fields.Boolean('From Avg. Used', readonly=True, copy=False,
                                help='Added by the plan from what the location used (not by hand).')
    status = fields.Selection([('request', 'To Request'), ('covered', 'Covered by Stock'),
                               ('nothing', 'Nothing Requested')], compute='_compute_status',
                              help='Covered by Stock: On Hand is at least what the plan needs (Avg. Used × Cover), '
                                   'so Suggested is 0. Type a Requested Qty to ask anyway.')
    approved_qty = fields.Float('Approved Qty', digits='Product Unit of Measure', copy=False,
                                help='Consolidated plan: set by the HOD. Location plan: its share of the HOD '
                                     'figure, in proportion to what it requested.')
    transfer_qty = fields.Float('Demand Qty', digits='Product Unit of Measure', copy=False,
                                help='Type the quantity to send now, then press Transfer.')
    move_ids = fields.One2many('stock.move', 'planning_product_id', string='Transfer Moves', readonly=True,
                               groups='stock.group_stock_user')
    transferred_qty = fields.Float('Delivered', digits='Product Unit of Measure',
                                   compute='_compute_transferred', store=True, recursive=True,
                                   help='Sent on the transfers of the plan (Received: those validated).')
    received_qty = fields.Float('Received', digits='Product Unit of Measure', compute='_compute_transferred',
                                store=True, recursive=True, help='Transferred and validated at the location.')
    remaining_qty = fields.Float('Remaining', digits='Product Unit of Measure', compute='_compute_transferred',
                                 store=True, recursive=True, help='Approved − Delivered.')

    # ── consolidation ──────────────────────────────────────────────────────
    consolidated_line_id = fields.Many2one('monthly.planning.product', string='Consolidated Line', readonly=True,
                                           index='btree_not_null', ondelete='set null', copy=False)
    location_line_ids = fields.One2many('monthly.planning.product', 'consolidated_line_id',
                                        string='Location Lines', readonly=True)
    purchase_requisition_ids = fields.Many2many('purchase.requisition', 'planning_product_requisition_rel',
                                                'line_id', 'requisition_id', string='Purchase Requisitions',
                                                readonly=True, copy=False)
    supply_picking_ids = fields.Many2many('stock.picking', 'planning_product_supply_picking_rel', 'line_id',
                                          'picking_id', string='Supply Transfers', readonly=True, copy=False)
    remarks = fields.Char()

    _sql_constraints = [
        ('product_unique', 'unique(plan_id, product_id)', 'A product is listed once in a plan.'),
        ('requested_positive', 'CHECK(requested_qty >= 0)', 'The requested quantity cannot be negative.'),
        ('approved_positive', 'CHECK(approved_qty >= 0)', 'The approved quantity cannot be negative.'),
        ('transfer_positive', 'CHECK(transfer_qty >= 0)', 'The demand quantity cannot be negative.'),
    ]

    # ── computes ───────────────────────────────────────────────────────────
    @api.depends('location_line_ids.requested_qty', 'location_line_ids.used_qty',
                 'location_line_ids.suggested_qty', 'plan_kind')
    def _compute_from_locations(self):
        """A consolidated line adds up its location lines; a location line
        keeps what was written on it."""
        for line in self:
            # a form's copy of a saved line keeps the saved values
            kept = line._origin if not line.id and line._origin else line
            for name in SUMMED:
                line[name] = (sum(line.location_line_ids.mapped(name)) if line.plan_kind == 'consolidated'
                              else kept[name])

    @api.depends('requested_qty', 'suggested_qty', 'used_qty', 'plan_kind')
    def _compute_status(self):
        for line in self:
            if line.plan_kind != 'location':
                line.status = False
            elif line.requested_qty > 0:
                line.status = 'request'
            elif line.used_qty > 0 and line.suggested_qty <= 0:
                line.status = 'covered'
            else:
                line.status = 'nothing'

    @api.onchange('product_id')
    def _onchange_product_id(self):
        """A previewed line given another product is a line by hand."""
        if self.from_trend and self.product_id != self._origin.product_id:
            self.from_trend = False
            self.used_qty = self.suggested_qty = 0.0

    @api.depends('product_id', 'plan_id.location_dest_id', 'plan_id.location_plan_ids', 'plan_kind')
    def _compute_on_hand_qty(self):
        for line in self:
            if not line.product_id:
                line.on_hand_qty = 0.0
            elif line.plan_kind == 'consolidated':
                # free in the warehouses the goods can leave from (not those they go to)
                warehouses = line.plan_id._supply_warehouses()
                line.on_hand_qty = line.product_id.sudo().with_context(
                    warehouse=warehouses.ids).free_qty if warehouses else 0.0
            else:
                location = line.plan_id._stock_location()
                line.on_hand_qty = line.product_id.with_context(location=location.id).qty_available \
                    if location else 0.0

    @api.depends('move_ids.state', 'move_ids.product_uom_qty', 'move_ids.quantity', 'approved_qty',
                 'location_line_ids.transferred_qty', 'location_line_ids.received_qty', 'plan_kind')
    def _compute_transferred(self):
        for line in self:
            if line.plan_kind == 'consolidated':
                line.transferred_qty = sum(line.location_line_ids.mapped('transferred_qty'))
                line.received_qty = sum(line.location_line_ids.mapped('received_qty'))
            else:
                moves = line.move_ids.filtered(lambda m: m.state != 'cancel')
                line.transferred_qty = sum(moves.mapped('product_qty'))
                line.received_qty = sum(moves.filtered(lambda m: m.state == 'done').mapped('product_qty'))
            line.remaining_qty = max(line.approved_qty - line.transferred_qty, 0.0)

    @api.depends('product_id', 'plan_id')
    def _compute_display_name(self):
        for line in self:
            line.display_name = '%s · %s' % (line.plan_id.display_name or '', line.product_id.display_name or '')

    # ── checks ─────────────────────────────────────────────────────────────
    def _check_user_change(self, keys, creating=False):
        """Who may change what, by the plan's step:
        - Location Plan in Draft: its products and Requested Qty;
        - Consolidated Plan approved by the Manager: the HOD's Approved Qty;
        - Location Plan approved: only Transfer Qty;
        - nothing else, ever (the system writes the rest)."""
        if self.env.context.get('planning_sync') or self.env.su:
            return
        keys = set(keys) - {'remarks', 'sequence'}
        if keys & SYSTEM_FIELDS:
            raise UserError(_('Avg. Used and Suggested are filled by the system: use Refresh.'))
        for line in self:
            plan = line.plan_id
            if plan.plan_kind == 'consolidated':
                if creating or keys - {'approved_qty'}:
                    raise UserError(_('%s adds up its location plans: change them in the location plans.',
                                      plan.display_name))
                if plan.state != 'manager':
                    raise UserError(_('The Approved Qty of %s is set by the HOD once the Manager has approved it, '
                                      'and is locked after the HOD approval.', plan.display_name))
                if not self.env.user.has_group(HOD):
                    raise AccessError(_('Only the HOD (Planning HOD) sets the approved quantities.'))
                continue
            if plan.state == 'draft':
                if keys - {'product_id', 'requested_qty', 'plan_id'}:
                    raise UserError(_('In Draft, the products and their Requested Qty are changed.'))
            elif plan.state == 'approved':
                if keys - {'transfer_qty'}:
                    raise UserError(_('%s is approved: its quantities are locked. Only Transfer Qty is typed.',
                                      plan.display_name))
            else:
                raise UserError(_('%(plan)s is %(state)s: its lines cannot be changed.', plan=plan.display_name,
                                  state=dict(plan._fields['state'].selection).get(plan.state)))

    def _changed_keys(self, vals, creating=False):
        """The fields vals really changes: the form also sends fields it
        shows but the user did not touch (Approved Qty 0, empty Remarks...).
        A new line: those with a value; a saved line: those whose value
        differs from what every line in self holds."""
        keys = set()
        for key, value in vals.items():
            field = self._fields.get(key)
            if creating:
                if value or key in ('product_id', 'requested_qty') or field is None:
                    keys.add(key)
                continue
            if field is None or field.type in ('one2many', 'many2many') or not self:
                keys.add(key)
                continue
            new = field.convert_to_cache(value, self)
            if any(field.convert_to_cache(line[key], line) != new for line in self):
                keys.add(key)
        return keys

    @api.model_create_multi
    def create(self, vals_list):
        if not (self.env.context.get('planning_sync') or self.env.su):
            for vals in vals_list:
                plan = self.env['monthly.planning'].browse(vals.get('plan_id'))
                keys = self._changed_keys(vals, creating=True) - {'plan_id'}
                self.new({'plan_id': plan.id})._check_user_change(keys, creating=True)
                if 'requested_qty' in vals:
                    vals['requested_edited'] = True
        return super().create(vals_list)

    def write(self, vals):
        if not (self.env.context.get('planning_sync') or self.env.su):
            self._check_user_change(self._changed_keys(vals))
        if 'requested_qty' in vals and not self.env.context.get('planning_sync'):
            vals = dict(vals, requested_edited=True)
        if 'transfer_qty' in vals:
            self._check_transfer_qty(vals['transfer_qty'])
        return super().write(vals)

    def unlink(self):
        if not (self.env.context.get('planning_sync') or self.env.su):
            for line in self:
                if line.plan_id.plan_kind == 'consolidated' or line.plan_id.state != 'draft':
                    raise UserError(_('Lines are removed from a Location Plan in Draft only.'))
        return super().unlink()

    def _check_transfer_qty(self, quantity):
        for line in self:
            if quantity and line.plan_id.state != 'approved':
                raise UserError(_('Transfers start once the HOD has approved the plan.'))
            # the plan's products may lie outside the user's product categories
            product = line.product_id.sudo()
            rounding = product.uom_id.rounding or 0.01
            if float_compare(line.transferred_qty + (quantity or 0.0), line.approved_qty,
                             precision_rounding=rounding) > 0:
                raise ValidationError(_(
                    '%(product)s: %(qty)s cannot be sent. Approved %(approved)s, already delivered '
                    '%(done)s: at most %(left)s more.', product=product.display_name, qty=quantity,
                    approved=line.approved_qty, done=line.transferred_qty, left=line.remaining_qty))

    # ── HOD share ──────────────────────────────────────────────────────────
    def _share_out(self):
        """Consolidated lines: their Approved Qty goes to the location lines in
        proportion to what each requested (whole pieces for counted goods,
        steps of the unit's rounding for weights and volumes)."""
        units = self.env.ref('uom.product_uom_categ_unit', raise_if_not_found=False)
        for line in self:
            locations = line.location_line_ids.sorted('id')
            uom = line.product_id.uom_id
            rounding = uom.rounding or 0.01
            # counted goods (Pcs, Units, Dozens) are shared in whole pieces
            step = max(rounding, 1.0) if units and uom.category_id == units else rounding
            shares = share_out(line.approved_qty, locations.mapped('requested_qty'), step)
            for location_line, share in zip(locations, shares):
                location_line.with_context(planning_sync=True).approved_qty = float_round(
                    share, precision_rounding=rounding)

    # ── transfer ───────────────────────────────────────────────────────────
    def _transfer(self):
        """One transfer per location plan, for the lines with a Demand Qty, to
        the plan's location: from the warehouse holding the goods (its
        Monthly Planning type and default source); the storekeeper may change
        the Source Location on the transfer. Returns the pickings."""
        Picking = self.env['stock.picking'].sudo()
        pickings = Picking
        for plan in self.plan_id:
            lines = self.filtered(lambda l: l.plan_id == plan and not float_is_zero(
                l.transfer_qty, precision_rounding=l.product_id.sudo().uom_id.rounding or 0.01))
            if not lines:
                continue
            if plan.state != 'approved':
                raise UserError(_('%s is not approved by the HOD: nothing can be transferred yet.',
                                  plan.display_name))
            for line in lines:
                line._check_transfer_qty(line.transfer_qty)
            dest = plan.sudo().location_dest_id
            if not dest:
                raise UserError(_('Set the location of %s first.', plan.display_name))
            picking_type, source = plan.sudo()._supply_route(
                [(line.product_id.sudo(), line.transfer_qty) for line in lines])
            picking = Picking.create({
                'picking_type_id': picking_type.id, 'location_id': source.id, 'location_dest_id': dest.id,
                'origin': _('Plan: %s', plan.display_name), 'scheduled_date': fields.Datetime.now(),
                'move_ids': [(0, 0, {
                    'name': line.product_id.sudo().display_name, 'product_id': line.product_id.id,
                    'product_uom_qty': line.transfer_qty, 'product_uom': line.product_id.sudo().uom_id.id,
                    'location_id': source.id, 'location_dest_id': dest.id, 'picking_type_id': picking_type.id,
                    'planning_product_id': line.id,
                }) for line in lines],
            })
            picking.action_confirm()
            picking.action_assign()
            lines.with_context(planning_sync=True).write({'transfer_qty': 0.0})
            plan.message_post(body=_('Transfer %(picking)s: %(lines)s', picking=picking._get_html_link(),
                                     lines=', '.join('%s %s %s' % (m.product_id.display_name, m.product_uom_qty,
                                                                   m.product_uom.name) for m in picking.move_ids)))
            pickings |= picking
        self.plan_id._check_done()
        return pickings


class StockMove(models.Model):
    _inherit = 'stock.move'

    planning_product_id = fields.Many2one('monthly.planning.product', string='Plan Line', readonly=True,
                                          index='btree_not_null', ondelete='set null', copy=False)

    def _prepare_move_split_vals(self, qty):
        # a backorder (or any split) of a planned transfer stays on its plan line:
        # otherwise the plan shows the backordered quantity as still to transfer
        vals = super()._prepare_move_split_vals(qty)
        if self.planning_product_id:
            vals['planning_product_id'] = self.planning_product_id.id
        return vals

    def write(self, vals):
        res = super().write(vals)
        if 'state' in vals:
            self.planning_product_id.sudo().plan_id._check_done()
        return res

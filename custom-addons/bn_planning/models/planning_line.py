import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

_logger = logging.getLogger(__name__)

STATUSES = [
    ('tentative', 'Tentative'),
    ('planned', 'Planned'),
    ('done', 'Done'),
    ('cancelled', 'Cancelled'),
    ('returned', 'Returned'),
]
# the statuses a line counts in totals, shortfall, requisitions and approval
COUNTED = ('planned', 'done')
PERIOD_RANK = {'daily': 0, 'weekly': 1, 'monthly': 2}
CHANNELS = [
    ('branch', 'Branch (POS cash)'),
    ('bank', 'Bank'),
    ('officer', 'Marfat officer'),
    ('delivery', 'Delivery (goods)'),
    ('other', 'Other'),
]

# The program documents that plan themselves: source model -> its document
# (the document whose deletion / Branch / Site the line follows) and how to
# find the sources of a Branch / Site. The values of each source come from its
# _planning_values() (models/sources.py).
SOURCES = {
    'welfare.line': {'parent': ('welfare', 'welfare_id'), 'node': ('node_id', 'welfare_id.node_id')},
    'welfare.recurring.line': {'parent': ('welfare', 'welfare_id'), 'node': ('node_id', 'welfare_id.node_id')},
    'advance.donation.lines': {'parent': ('advance.donation', 'advance_donation_id'),
                               'node': ('advance_donation_id.node_id',)},
    'sadqa.jariya.line': {'parent': ('sadqa.jariya', 'application_id'), 'node': ('node_id', 'application_id.node_id')},
    'sadqa.jariya.recurring.line': {'parent': ('sadqa.jariya', 'application_id'),
                                    'node': ('node_id', 'application_id.node_id')},
    'medical.equipment.line': {'parent': ('medical.equipment', 'medical_equipment_id'),
                               'node': ('medical_equipment_id.node_id',)},
    'microfinance': {'parent': None, 'node': ('node_id',)},
    'microfinance.line': {'parent': ('microfinance', 'microfinance_id'), 'node': ('microfinance_id.node_id',)},
}

# what a user may still change on a line the program owns (automatic) or on a
# manual line of a plan no longer editable
LINK_FIELDS = {'purchase_requisition_id', 'purchase_requisition_ids', 'transfer_picking_id'}
# what the planner types on a manual line
MANUAL_FIELDS = {'plan_id', 'program_id', 'date', 'product_id', 'quantity', 'amount', 'location_id', 'description',
                 'partner_id'}


class PlanningLine(models.Model):
    _name = 'planning.line'
    _description = 'Plan Line'
    _order = 'date, id'

    plan_id = fields.Many2one('monthly.planning', string='Plan', index=True, ondelete='set null', readonly=True,
                              help='The shortest open plan of the Branch / Site covering the line.')
    plan_state = fields.Selection(related='plan_id.state', string='Plan Status')
    plan_period = fields.Selection(related='plan_id.period', string='Plan Period', store=True)
    program_id = fields.Many2one('planning.program', string='Program', required=True, ondelete='restrict',
                                 index=True)
    program_kind = fields.Selection(related='program_id.kind', string='Program Kind')

    # the program line (automatic lines); empty for a manual line
    source_model = fields.Char('Source Model', readonly=True, index=True, copy=False)
    source_id = fields.Integer('Source ID', readonly=True, index=True, copy=False)
    source_role = fields.Char('Source Role', readonly=True, copy=False,
                              help='One program line may give two plan lines (e.g. goods out and deposit in).')
    source_name = fields.Char('Source', readonly=True, copy=False)
    is_auto = fields.Boolean('Automatic', compute='_compute_is_auto', store=True, index=True)
    active = fields.Boolean(default=True)

    date = fields.Date(required=True, index=True, default=lambda self: self._default_date())
    source_node_id = fields.Many2one('account.analytic.account', readonly=True, copy=False)
    source_warehouse_id = fields.Many2one('stock.warehouse', readonly=True, copy=False)
    node_id = fields.Many2one('account.analytic.account', string='Branch / Site', compute='_compute_node_id',
                              store=True, index=True)
    warehouse_id = fields.Many2one('stock.warehouse', string='Warehouse', compute='_compute_warehouse_id',
                                   store=True, index=True)
    location_id = fields.Many2one('stock.location', string='Location', domain="[('usage', '=', 'internal')]",
                                  help='Where the goods of a manual line go (the internal transfer of the plan).')
    product_id = fields.Many2one('product.product', string='Product', index=True)
    uom_id = fields.Many2one(related='product_id.uom_id', string='UoM')
    quantity = fields.Float('Quantity', digits='Product Unit of Measure')
    amount = fields.Float('Amount', compute='_compute_amount', store=True, readonly=False,
                          help='Automatic lines: the program line\'s amount. Manual lines: quantity × product cost.')
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id, readonly=True)
    direction = fields.Selection([('out', 'Out'), ('in', 'In')], default='out', required=True,
                                 help='Out: a disbursement. In: money received (Microfinance instalment, deposit).')
    kind = fields.Selection([('goods', 'Goods'), ('cash', 'Cash')], compute='_compute_kind', store=True,
                            readonly=False, required=True, default='goods')
    payment_channel = fields.Selection(CHANNELS, string='Payment Type', default='delivery')
    partner_id = fields.Many2one('res.partner', string='Beneficiary', index='btree_not_null')
    description = fields.Char()
    status = fields.Selection(STATUSES, default='planned', required=True, index=True,
                              help='Tentative: the application is not approved yet; it never counts in a '
                                   'shortfall, requisition or approval.')

    # frozen at approval
    frozen = fields.Boolean('Frozen', readonly=True, copy=False,
                            help='Its figures were frozen by the approval of its plan.')
    planned_qty = fields.Float('Planned Qty', readonly=True, copy=False, digits='Product Unit of Measure')
    planned_amount = fields.Float('Planned Amount', readonly=True, copy=False)
    added_after_approval = fields.Boolean('Added after approval', compute='_compute_added_after_approval',
                                          store=True)
    counted_qty = fields.Float('Current Qty', compute='_compute_counted', store=True,
                               digits='Product Unit of Measure')
    counted_amount = fields.Float('Current Amount', compute='_compute_counted', store=True)
    variance_qty = fields.Float('Variance Qty', compute='_compute_counted', store=True,
                                digits='Product Unit of Measure')
    variance_amount = fields.Float('Variance Amount', compute='_compute_counted', store=True)
    done_amount = fields.Float('Actual Amount', compute='_compute_counted', store=True)
    cash_out = fields.Float('Cash Out', compute='_compute_counted', store=True)
    cash_in = fields.Float('Cash In', compute='_compute_counted', store=True)
    net_cash = fields.Float('Net Cash', compute='_compute_counted', store=True)

    purchase_requisition_id = fields.Many2one('purchase.requisition', string='Latest Purchase Requisition',
                                              readonly=True, copy=False)
    purchase_requisition_ids = fields.Many2many('purchase.requisition', 'planning_line_purchase_requisition_rel',
                                                'line_id', 'requisition_id', string='Purchase Requisitions',
                                                readonly=True, copy=False)
    transfer_picking_id = fields.Many2one('stock.picking', string='Internal Transfer', readonly=True, copy=False)
    transferred = fields.Boolean(compute='_compute_transferred', store=True)
    on_hand_qty = fields.Float('On Hand', compute='_compute_on_hand_qty', compute_sudo=True, digits='Product Unit of Measure',
                               help="On hand in the line's warehouse.")
    covered_qty = fields.Float(
        'Covered', compute='_compute_stock_cover', compute_sudo=True, digits='Product Unit of Measure',
        help="What the free stock of the line's warehouse covers, shared out over the planned goods lines "
             "of the product by date (earliest first).")
    short_qty = fields.Float('Forecast', compute='_compute_stock_cover', compute_sudo=True, digits='Product Unit of Measure',
                             help='Quantity not covered by the free stock of its warehouse.')
    supply_picking_ids = fields.Many2many(
        'stock.picking', 'planning_line_supply_picking_rel', 'line_id', 'picking_id',
        string='Supply Transfers', readonly=True, copy=False,
        help='Transfers from other warehouses with spare stock, made by the shortfall wizard.')
    is_overdue = fields.Boolean('Overdue', compute='_compute_is_overdue', search='_search_is_overdue')

    _sql_constraints = [
        ('source_unique', 'unique(source_model, source_id, source_role)',
         'A program line has one plan line per role.'),
        ('quantity_positive', 'CHECK(quantity >= 0)', 'The quantity cannot be negative.'),
    ]

    # ── defaults and computes ──────────────────────────────────────────────
    @api.model
    def _default_date(self):
        today = fields.Date.context_today(self)
        plan = self.env['monthly.planning'].browse(self.env.context.get('default_plan_id'))
        if plan.exists() and plan.from_date and plan.from_date > today:
            return plan.from_date
        return today

    @api.depends('source_model')
    def _compute_is_auto(self):
        for line in self:
            line.is_auto = bool(line.source_model)

    @api.depends('is_auto', 'source_node_id', 'plan_id.node_id')
    def _compute_node_id(self):
        for line in self:
            line.node_id = line.source_node_id if line.is_auto else line.plan_id.node_id

    @api.depends('is_auto', 'source_warehouse_id', 'node_id', 'plan_id.warehouse_id')
    def _compute_warehouse_id(self):
        Warehouse = self.env['stock.warehouse'].sudo()
        by_node = {}
        for line in self:
            if not line.is_auto:
                line.warehouse_id = line.plan_id.warehouse_id
            elif line.source_warehouse_id:
                line.warehouse_id = line.source_warehouse_id
            else:
                if line.node_id.id not in by_node:
                    try:
                        by_node[line.node_id.id] = Warehouse._warehouse_for_branch(line.node_id)
                    except UserError:  # several warehouses, no default: per product below
                        by_node[line.node_id.id] = None
                warehouse = by_node[line.node_id.id]
                if warehouse is None:
                    # the branch warehouse holding the product, else its first one (never an error here)
                    warehouses = Warehouse._branch_warehouses(line.node_id)
                    warehouse = next((w for w in warehouses if line.product_id.type == 'product'
                                      and line.product_id.with_context(warehouse=w.id).qty_available >= line.quantity),
                                     warehouses[:1])
                line.warehouse_id = warehouse

    @api.depends('is_auto', 'product_id', 'quantity')
    def _compute_amount(self):
        for line in self:
            if line.is_auto:
                line.amount = line.amount
            else:
                line.amount = line.quantity * line.product_id.standard_price

    @api.depends('product_id')
    def _compute_kind(self):
        for line in self:
            if line.is_auto and line.kind:
                line.kind = line.kind
            else:
                line.kind = self._kind_of(line.product_id)

    @api.model
    def _kind_of(self, product):
        return 'goods' if product and product.type in ('product', 'consu') else 'cash'

    @api.depends('plan_id.state', 'frozen', 'status')
    def _compute_added_after_approval(self):
        for line in self:
            line.added_after_approval = (line.plan_id.state in ('approved', 'closed') and not line.frozen
                                         and line.status in COUNTED)

    @api.depends('status', 'quantity', 'amount', 'planned_qty', 'planned_amount', 'direction', 'kind',
                 'plan_id.state')
    def _compute_counted(self):
        for line in self:
            counted = line.status in COUNTED
            line.counted_qty = line.quantity if counted else 0.0
            line.counted_amount = line.amount if counted else 0.0
            # a variance exists once the plan's figures are frozen (approved)
            approved = line.plan_id.state in ('approved', 'closed')
            line.variance_qty = line.counted_qty - line.planned_qty if approved else 0.0
            line.variance_amount = line.counted_amount - line.planned_amount if approved else 0.0
            line.done_amount = line.amount if line.status == 'done' else 0.0
            # the cash forecast: every line not cancelled / returned (tentative
            # ones are filtered apart in the views)
            live = line.kind == 'cash' and line.status not in ('cancelled', 'returned')
            line.cash_out = line.amount if live and line.direction == 'out' else 0.0
            line.cash_in = line.amount if live and line.direction == 'in' else 0.0
            line.net_cash = line.cash_in - line.cash_out

    @api.depends('transfer_picking_id')
    def _compute_transferred(self):
        for line in self:
            line.transferred = bool(line.transfer_picking_id)

    @api.depends('product_id', 'warehouse_id')
    def _compute_on_hand_qty(self):
        for line in self:
            location = line.warehouse_id.lot_stock_id
            line.on_hand_qty = (line.product_id.with_context(location=location.id).qty_available
                                if line.product_id and location else 0.0)

    def _open_supply_pickings(self):
        return self.sudo().supply_picking_ids.filtered(lambda p: p.state != 'cancel')

    @api.depends('product_id', 'warehouse_id', 'quantity', 'date', 'status', 'kind')
    def _compute_stock_cover(self):
        """The free stock of a warehouse covers its planned goods lines of a
        product by date, so two lines never count the same stock."""
        for line in self:
            # without stock figures (consumables, no warehouse): all of it is short
            planned_goods = line.kind == 'goods' and line.status == 'planned' and line.product_id
            line.covered_qty = 0.0
            line.short_qty = line.quantity if planned_goods else 0.0
        goods = self.filtered(lambda l: l.kind == 'goods' and l.status == 'planned' and l.product_id
                              and l.warehouse_id.lot_stock_id and l.product_id.type == 'product')
        for (product, warehouse) in {(l.product_id, l.warehouse_id) for l in goods}:
            free = max(product.sudo().with_context(location=warehouse.sudo().lot_stock_id.id).free_qty, 0.0)
            siblings = self.sudo().search([
                ('product_id', '=', product.id), ('warehouse_id', '=', warehouse.id),
                ('kind', '=', 'goods'), ('status', '=', 'planned')], order='date, id')
            mine = goods.filtered(lambda l: l.product_id == product and l.warehouse_id == warehouse)
            # the lines being computed in their current (maybe unsaved) values
            ordered = [mine.filtered(lambda l: l._origin == sibling)[:1] or sibling for sibling in siblings]
            ordered += [line for line in mine if not line._origin]
            for record in ordered:
                covered = min(max(record.quantity, 0.0), free)
                free -= covered
                if record in mine:
                    record.covered_qty = covered
                    record.short_qty = record.quantity - covered

    def _compute_is_overdue(self):
        today = fields.Date.context_today(self)
        for line in self:
            line.is_overdue = line.status == 'planned' and line.date and line.date < today

    def _search_is_overdue(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            raise UserError(_('Unsupported search on Overdue.'))
        domain = [('status', '=', 'planned'), ('date', '<', fields.Date.context_today(self))]
        if (operator == '=') == value:
            return domain
        return ['!', '&'] + domain

    @api.depends('product_id', 'program_id', 'source_name', 'description', 'date')
    def _compute_display_name(self):
        for line in self:
            label = line.source_name or line.description or line.product_id.display_name or line.program_id.name
            line.display_name = '%s · %s' % (label or _('Line'), line.date or '')

    # ── checks ─────────────────────────────────────────────────────────────
    @api.constrains('plan_id', 'date', 'program_id', 'source_model')
    def _check_manual_line(self):
        if self.env.context.get('planning_migration'):
            return
        for line in self.filtered(lambda l: not l.is_auto):
            plan = line.plan_id
            if not plan:
                raise ValidationError(_('A manual line belongs to a plan.'))
            if line.program_id.kind != 'manual':
                raise ValidationError(_('"%s" plans itself: its lines come from the program, they are not '
                                        'entered in a plan.', line.program_id.name))
            if not (plan.from_date <= line.date <= plan.to_date):
                raise ValidationError(_('Line date %(date)s is outside the plan %(plan)s (%(start)s → %(end)s).',
                                        date=line.date, plan=plan.display_name, start=plan.from_date,
                                        end=plan.to_date))
            if plan.program_ids and line.program_id not in plan.program_ids:
                raise ValidationError(_('The plan %(plan)s is limited to %(programs)s: "%(program)s" is not one '
                                        'of them.', plan=plan.display_name,
                                        programs=', '.join(plan.program_ids.mapped('name')),
                                        program=line.program_id.name))

    def _check_user_change(self, vals):
        """What planners may change: never a program's line (it is corrected in
        the program), and a manual line only while its plan is not approved."""
        if self.env.context.get('planning_sync') or self.env.su and self.env.context.get('planning_migration'):
            return
        keys = set(vals)
        for line in self:
            if line.is_auto:
                if keys - LINK_FIELDS - {'location_id'}:
                    raise UserError(_('%s comes from its program: correct it there.', line.display_name))
                continue
            if line.plan_id.state not in ('draft', 'submitted') and keys - LINK_FIELDS - {'status', 'active'}:
                raise UserError(_('The plan %(plan)s is %(state)s: its lines can no longer be changed. A Planning '
                                  'Manager sets it back to Draft first.', plan=line.plan_id.display_name,
                                  state=dict(line.plan_id._fields['state'].selection).get(line.plan_id.state)))

    # ── CRUD ───────────────────────────────────────────────────────────────
    @api.model_create_multi
    def create(self, vals_list):
        sync = self.env.context.get('planning_sync') or self.env.context.get('planning_migration')
        if not sync:
            today = fields.Date.context_today(self)
            Plan = self.env['monthly.planning']
            for vals in vals_list:
                if vals.get('source_model'):
                    raise UserError(_('Automatic lines are created by their program, not by hand.'))
                plan = Plan.browse(vals.get('plan_id'))
                if plan and plan.state not in ('draft', 'submitted'):
                    raise UserError(_('Lines are added to a plan in Draft or Submitted: %s is not.',
                                      plan.display_name))
                date = fields.Date.to_date(vals.get('date')) if vals.get('date') else None
                if date and date < today:
                    raise ValidationError(_('A planned line cannot be in the past (%s).', date))
                if plan and not vals.get('location_id') and plan.location_dest_id:
                    vals['location_id'] = plan.location_dest_id.id
        return super().create(vals_list)

    def write(self, vals):
        self._check_user_change(vals)
        if not self.env.context.get('planning_sync') and 'date' in vals and vals['date']:
            if fields.Date.to_date(vals['date']) < fields.Date.context_today(self):
                raise ValidationError(_('A planned line cannot be moved into the past (%s).', vals['date']))
        return super().write(vals)

    def unlink(self):
        if not self.env.context.get('planning_sync'):
            for line in self:
                if line.is_auto:
                    raise UserError(_('%s comes from its program: it leaves the plan when the program line is '
                                      'removed or cancelled.', line.display_name))
                if line.plan_id and line.plan_id.state not in ('draft', 'submitted'):
                    raise UserError(_('The plan %s is no longer editable: its lines cannot be deleted.',
                                      line.plan_id.display_name))
        return super().unlink()

    # ── manual line status ─────────────────────────────────────────────────
    def _set_status(self, status):
        for line in self:
            if line.is_auto:
                raise UserError(_('%s follows its program: its status changes there.', line.display_name))
        self.write({'status': status})

    def action_mark_done(self):
        self.filtered(lambda l: l.status == 'planned')._set_status('done')

    def action_mark_planned(self):
        self.filtered(lambda l: l.status in ('done', 'cancelled'))._set_status('planned')

    def action_cancel(self):
        self.filtered(lambda l: l.status == 'planned')._set_status('cancelled')

    def action_open_source(self):
        self.ensure_one()
        if not self.is_auto:
            return False
        record = self.env[self.source_model].browse(self.source_id).exists()
        if not record:
            raise UserError(_('The program line no longer exists.'))
        # open the program's document (its form shows the line)
        parent = SOURCES.get(self.source_model, {}).get('parent')
        target = record[parent[1]] if parent and record[parent[1]] else record
        return {'type': 'ir.actions.act_window', 'res_model': target._name, 'res_id': target.id,
                'view_mode': 'form', 'target': 'current'}

    # ── which plan ─────────────────────────────────────────────────────────
    def _plan_covers(self, plan):
        self.ensure_one()
        return bool(plan and plan.node_id == self.node_id and plan.from_date <= self.date <= plan.to_date
                    and (not plan.program_ids or self.program_id in plan.program_ids))

    def _best_plan(self):
        """The shortest open plan of the line's Branch / Site whose dates and
        program focus cover it (daily, then weekly, then monthly)."""
        self.ensure_one()
        if not self.node_id or not self.date:
            return self.env['monthly.planning']
        plans = self.env['monthly.planning'].sudo().search([
            ('node_id', '=', self.node_id.id), ('from_date', '<=', self.date), ('to_date', '>=', self.date),
            ('state', '!=', 'closed'), '|', ('program_ids', '=', False), ('program_ids', 'in', self.program_id.ids),
        ])
        return plans.sorted(lambda p: (PERIOD_RANK.get(p.period, 9), -p.from_date.toordinal(), p.id))[:1]

    def _assign_plans(self):
        """Put each automatic line in its plan. A line stays in a plan that
        still covers it once that plan is past Submitted (approved, closed);
        otherwise it goes to the shortest open plan covering it, or waits
        unassigned until one is created."""
        for line in self.sudo().with_context(planning_sync=True, active_test=False):
            if not line.is_auto or not line.active:
                continue
            current = line.plan_id
            if current and current.state not in ('draft', 'submitted') and line._plan_covers(current):
                continue
            best = line._best_plan()
            if best == current:
                continue
            if current and line._plan_covers(current) and not best:
                continue
            vals = {'plan_id': best.id}
            if line.frozen:
                # its frozen figures were the old plan's
                vals.update(frozen=False, planned_qty=0.0, planned_amount=0.0)
            line.write(vals)

    # ── sync from the program lines ────────────────────────────────────────
    @api.model
    def _program_by_code(self):
        return {p.code: p for p in self.env['planning.program'].sudo().with_context(active_test=False).search([])}

    @api.model
    def _planning_sync(self, records):
        """Bring the plan lines of these program lines up to date. Never blocks
        the program: a failure is logged and the nightly job tries again."""
        if not records or self.env.context.get('planning_skip_sync') or records._name not in SOURCES:
            return
        try:
            with self.env.cr.savepoint():
                self._sync_records(records)
        except Exception:
            # e.g. a program line not valid yet by its own rules (reading its
            # computed amounts checks them): the program goes on, Planning
            # catches up later
            _logger.warning('Planning: the plan lines of %s %s could not be updated now (the nightly job '
                            'retries).', records._name, records.ids, exc_info=True)

    @api.model
    def _sync_records(self, records):
        Line = self.sudo().with_context(planning_sync=True, active_test=False)
        model = records._name
        existing = Line.search([('source_model', '=', model), ('source_id', 'in', records.ids)])
        index = {(line.source_id, line.source_role): line for line in existing}
        programs = self._program_by_code()
        creates, touched = [], Line
        sources = self.env[model].sudo().with_context(active_test=False).browse(records.ids).exists()
        for rec in sources:
            for vals in rec._planning_values():
                vals = self._normalize_source_values(vals, programs)
                role = vals.pop('source_role', 'main')
                line = index.pop((rec.id, role), None)
                if line:
                    changed = line._changed_values(vals)
                    if changed:
                        line.write(changed)
                        touched |= line
                else:
                    creates.append(dict(vals, source_model=model, source_id=rec.id, source_role=role))
        obsolete = Line.browse([line.id for line in index.values()])
        if obsolete:
            obsolete.unlink()
        new = Line.create(creates) if creates else Line
        (touched | new)._assign_plans()
        return new | touched

    @api.model
    def _normalize_source_values(self, vals, programs):
        vals = dict(vals)
        program = programs.get(vals.pop('program'))
        if not program:
            raise UserError(_('Planning program missing for %s.', vals.get('source_name')))
        vals['program_id'] = program.id
        for key in ('product_id', 'partner_id', 'source_node_id', 'source_warehouse_id'):
            if key in vals:
                vals[key] = vals[key].id if isinstance(vals[key], models.BaseModel) else (vals[key] or False)
        vals.setdefault('direction', 'out')
        vals.setdefault('quantity', 0.0)
        vals.setdefault('amount', 0.0)
        vals['quantity'] = max(vals['quantity'] or 0.0, 0.0)
        if not vals['amount'] and vals.get('kind') == 'goods' and vals.get('product_id'):
            # goods given in kind carry no amount in the program: valued at cost
            vals['amount'] = vals['quantity'] * self.env['product.product'].browse(vals['product_id']).standard_price
        return vals

    def _changed_values(self, vals):
        self.ensure_one()
        changed = {}
        for key, value in vals.items():
            field = self._fields[key]
            current = self[key]
            if field.type == 'many2one':
                current = current.id
                value = value or False
            elif field.type == 'float':
                if float_compare(current or 0.0, value or 0.0, precision_digits=4) == 0:
                    continue
            elif field.type == 'date':
                value = fields.Date.to_date(value) if value else False
                current = current or False
            if current != value:
                changed[key] = value
        return changed

    @api.model
    def _planning_sync_parents(self, parents):
        """A program document changed (status, type...): its lines follow."""
        if not parents or self.env.context.get('planning_skip_sync'):
            return
        for model, spec in SOURCES.items():
            if model not in self.env:
                continue
            if model == parents._name:
                self._planning_sync(parents)
            elif spec['parent'] and spec['parent'][0] == parents._name:
                children = self.env[model].sudo().with_context(active_test=False).search(
                    [(spec['parent'][1], 'in', parents.ids)])
                self._planning_sync(children)

    @api.model
    def _planning_drop(self, model, ids):
        """The program lines are deleted: so are their plan lines."""
        if ids:
            self.sudo().with_context(planning_sync=True, active_test=False).search(
                [('source_model', '=', model), ('source_id', 'in', list(ids))]).unlink()

    @api.model
    def _planning_drop_parents(self, parents):
        for model, spec in SOURCES.items():
            if model not in self.env:
                continue
            if model == parents._name:
                self._planning_drop(model, parents.ids)
            elif spec['parent'] and spec['parent'][0] == parents._name:
                children = self.env[model].sudo().with_context(active_test=False).search(
                    [(spec['parent'][1], 'in', parents.ids)])
                self._planning_drop(model, children.ids)

    @api.model
    def _resync(self, node=None, batch=500):
        """Re-check every program line (nightly job, Refresh): missing plan
        lines are created, changed ones updated, those of deleted program
        lines removed. With a Branch / Site: only its program lines."""
        counts = {}
        for model, spec in SOURCES.items():
            if model not in self.env:
                continue
            Model = self.env[model].sudo().with_context(active_test=False)
            domain = []
            if node:
                paths = spec['node']
                domain = ['|'] * (len(paths) - 1) + [(path, '=', node.id) for path in paths]
            ids = Model.search(domain).ids
            for start in range(0, len(ids), batch):
                self._sync_records(Model.browse(ids[start:start + batch]))
            # plan lines whose program line is gone (deleted by the database)
            line_domain = [('source_model', '=', model)]
            if node:
                line_domain.append(('node_id', '=', node.id))
            lines = self.sudo().with_context(active_test=False).search(line_domain)
            gone = set(lines.mapped('source_id')) - set(Model.browse(lines.mapped('source_id')).exists().ids)
            if gone:
                self._planning_drop(model, gone)
            counts[model] = len(ids)
        if not node:
            # unassigned lines: a plan may cover them now
            self.sudo().search([('is_auto', '=', True), ('plan_id', '=', False)])._assign_plans()
        return counts

    @api.model
    def _cron_resync(self):
        counts = self._resync()
        _logger.info('Planning: program lines re-checked: %s', counts)

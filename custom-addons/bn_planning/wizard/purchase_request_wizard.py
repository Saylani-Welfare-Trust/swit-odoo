from datetime import datetime, time as dtime

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare


class PlanningLinePr(models.Model):
    _inherit = 'planning.line'

    def _open_pr_wizard(self, mode='full'):
        """The goods shortfall of these lines → Purchase Requisition. Only
        planned goods count: tentative, done, cancelled lines never do."""
        lines = self.filtered(lambda l: l.kind == 'goods' and l.status == 'planned' and l.product_id)
        if not lines:
            raise UserError(_('Select planned goods lines: tentative, done and cancelled lines are not purchased.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Generate Difference Purchase Requisition') if mode == 'difference'
            else _('Generate Purchase Requisition'),
            'res_model': 'monthly.planning.pr.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'planning_line_ids': lines.ids, 'default_mode': mode},
        }

    def action_generate_purchase_requisition(self):
        return self._open_pr_wizard('full')

    def action_generate_difference_purchase_requisition(self):
        return self._open_pr_wizard('difference')


class MonthlyPlanningPrWizard(models.TransientModel):
    _name = 'monthly.planning.pr.wizard'
    _description = 'Generate Purchase Requisition from Plan Lines'

    origin = fields.Char(string='Source', default='Planning')
    planning_line_ids = fields.Many2many('planning.line', string='Plan Lines')
    line_ids = fields.One2many('monthly.planning.pr.wizard.line', 'wizard_id', string='Products')
    mode = fields.Selection([('full', 'Full Demand'), ('difference', 'Difference Only')], string='Mode',
                            default='full', required=True)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if self.env.context.get('planning_product_ids'):
            return self._defaults_from_products(res)
        line_ids = self.env.context.get('planning_line_ids')
        if not line_ids:
            return res
        mode = self.env.context.get('default_mode') or 'full'
        res['mode'] = mode
        lines = self.env['planning.line'].browse(line_ids).filtered(
            lambda l: l.kind == 'goods' and l.status == 'planned' and l.product_id)
        res['planning_line_ids'] = [(6, 0, lines.ids)]
        if mode == 'full':
            linked = lines.filtered(lambda l: l.purchase_requisition_ids or l._open_supply_pickings())
            if linked:
                raise ValidationError(_(
                    'These lines already have a Purchase Requisition or a supply transfer:\n\n%s\n\n'
                    'Use "Difference" to top them up.',
                    '\n'.join('• %s: %s' % (l.display_name, ', '.join(
                        (l.purchase_requisition_ids.mapped('name') + l._open_supply_pickings().mapped('name'))))
                              for l in linked)))
        today = fields.Date.context_today(self)
        aggregated = {}
        for line in lines:
            # own stock first: per product and warehouse
            entry = aggregated.setdefault((line.product_id, line.warehouse_id), {
                'product': line.product_id, 'warehouse': line.warehouse_id, 'demand': 0.0,
                'date': line.date, 'lines': self.env['planning.line']})
            entry['demand'] += line.quantity
            entry['date'] = min(entry['date'], line.date)
            entry['lines'] |= line
        taken = {}
        wiz_lines = []
        for entry in sorted(aggregated.values(), key=lambda e: (e['product'].display_name or '', e['date'])):
            product, warehouse = entry['product'], entry['warehouse']
            # its share of the warehouse's free stock: shared out by date over
            # every planned line of the product there (Covered / Short)
            free = sum(entry['lines'].mapped('covered_qty'))
            short = sum(entry['lines'].mapped('short_qty'))
            already = 0.0
            if mode == 'difference':
                for pr in entry['lines'].mapped('purchase_requisition_ids'):
                    already += sum(pr.line_ids.filtered(lambda l: l.product_id == product).mapped('product_qty'))
                # transfers already made for them
                already += sum(entry['lines']._open_supply_pickings().move_ids.filtered(
                    lambda m: m.product_id == product and m.state != 'cancel').mapped('product_qty'))
            need = max(short - already, 0.0)
            # then the surplus of the other warehouses (after their own plans)
            surplus = self._surplus(product, warehouse, taken, today)
            transfer = min(need, sum(surplus.values()))
            self._take(product, surplus, transfer, taken)
            wiz_lines.append((0, 0, {
                'product_id': product.id, 'uom_id': product.uom_id.id, 'warehouse_id': warehouse.id,
                'demand_qty': entry['demand'], 'already_ordered_qty': already, 'on_hand_qty': free,
                'need_qty': need, 'available_elsewhere_qty': sum(surplus.values()),
                'transfer_qty': transfer, 'order_qty': need - transfer, 'date_required': entry['date'],
                'price_unit': product.standard_price, 'source_line_ids': [(6, 0, entry['lines'].ids)],
            }))
        res['line_ids'] = wiz_lines
        return res

    def _defaults_from_products(self, res):
        """A consolidated plan: per product, its approved quantity (the
        requested total before the HOD), less the free stock of its source
        location, less what was already ordered (Difference); then the
        surplus of the other warehouses."""
        mode = self.env.context.get('default_mode') or 'full'
        res['mode'] = mode
        lines = self.env['monthly.planning.product'].browse(self.env.context['planning_product_ids']).filtered(
            lambda l: l.plan_id.plan_kind == 'consolidated' and (l.approved_qty or l.requested_qty) > 0)
        if mode == 'full':
            linked = lines.filtered(lambda l: l.purchase_requisition_ids or l.supply_picking_ids)
            if linked:
                raise ValidationError(_(
                    'These products already have a Purchase Requisition or a supply transfer: %s. '
                    'Use "Difference" to top them up.', ', '.join(linked.product_id.mapped('display_name'))))
        today = fields.Date.context_today(self)
        taken, wiz_lines = {}, []
        for line in lines.sorted(lambda l: l.product_id.display_name or ''):
            plan, product = line.plan_id, line.product_id
            location = plan._stock_location()
            demand = line.approved_qty or line.requested_qty
            free = max(product.sudo().with_context(location=location.id).free_qty, 0.0) if location else 0.0
            covered = min(free, demand)
            already = 0.0
            if mode == 'difference':
                for pr in line.purchase_requisition_ids:
                    already += sum(pr.line_ids.filtered(lambda l: l.product_id == product).mapped('product_qty'))
                already += sum(line.supply_picking_ids.filtered(lambda p: p.state != 'cancel').move_ids.filtered(
                    lambda m: m.product_id == product and m.state != 'cancel').mapped('product_qty'))
            need = max(demand - covered - already, 0.0)
            surplus = self._surplus(product, plan.warehouse_id, taken, today)
            transfer = min(need, sum(surplus.values()))
            self._take(product, surplus, transfer, taken)
            wiz_lines.append((0, 0, {
                'product_id': product.id, 'uom_id': product.uom_id.id, 'warehouse_id': plan.warehouse_id.id,
                'location_id': location.id, 'demand_qty': demand, 'already_ordered_qty': already,
                'on_hand_qty': covered, 'need_qty': need, 'available_elsewhere_qty': sum(surplus.values()),
                'transfer_qty': transfer, 'order_qty': need - transfer,
                'date_required': max(plan.from_date, today), 'price_unit': product.standard_price,
                'source_product_ids': [(6, 0, line.ids)],
            }))
        res['line_ids'] = wiz_lines
        return res

    # ── stock: own first, then the other warehouses' surplus ──────────────
    @api.model
    def _free_qty(self, product, warehouse):
        """Free (on hand, not reserved) in the warehouse's stock. Read as
        superuser: a planner sees every warehouse's stock figure."""
        location = warehouse.sudo().lot_stock_id
        return max(product.sudo().with_context(location=location.id).free_qty, 0.0) if location else 0.0

    @api.model
    def _surplus(self, product, warehouse, taken, today):
        """{warehouse: quantity} another warehouse can give: its free stock
        less its own planned demand from today on, less what this wizard
        already takes from it."""
        Warehouse = self.env['stock.warehouse'].sudo()
        others = Warehouse.search([('company_id', '=', (warehouse.company_id or self.env.company).id),
                                   ('id', '!=', warehouse.id)])
        planned = {wh.id: qty for wh, qty in self.env['planning.line'].sudo()._read_group(
            [('product_id', '=', product.id), ('warehouse_id', 'in', others.ids), ('kind', '=', 'goods'),
             ('status', '=', 'planned'), ('date', '>=', today)], ['warehouse_id'], ['quantity:sum'])}
        surplus = {}
        for other in others:
            left = self._free_qty(product, other) - planned.get(other.id, 0.0) - taken.get((product.id, other.id), 0.0)
            if left > 0:
                surplus[other] = left
        return surplus

    @api.model
    def _take(self, product, surplus, quantity, taken):
        """Take ``quantity`` from the largest surpluses first: [(warehouse, qty)]."""
        allocation = []
        for other, left in sorted(surplus.items(), key=lambda item: -item[1]):
            if quantity <= 0:
                break
            qty = min(left, quantity)
            allocation.append((other, qty))
            taken[(product.id, other.id)] = taken.get((product.id, other.id), 0.0) + qty
            quantity -= qty
        return allocation, quantity

    def _create_supply_transfers(self, lines):
        """Transfers from the warehouses with a surplus to those short, one
        per (from, to) warehouse. Superuser: the planner moves stock between
        Branches / Sites; each transfer is posted on the plans."""
        today = fields.Date.context_today(self)
        taken = {}
        by_route = {}
        for line in lines:
            surplus = self._surplus(line.product_id, line.warehouse_id, taken, today)
            allocation, missing = self._take(line.product_id, surplus, line.transfer_qty, taken)
            if float_compare(missing, 0.0, precision_rounding=line.product_id.uom_id.rounding) > 0:
                raise ValidationError(_(
                    '%(product)s: only %(qty)s %(unit)s can be transferred from the other warehouses now '
                    '(Transfer Qty %(asked)s).', product=line.product_id.display_name,
                    qty=round(line.transfer_qty - missing, 4), unit=line.product_id.uom_id.name,
                    asked=line.transfer_qty))
            for other, qty in allocation:
                by_route.setdefault((other, line.warehouse_id, line.location_id or line.warehouse_id.lot_stock_id),
                                    []).append((line, qty))
        Picking = self.env['stock.picking'].sudo()
        pickings = Picking
        for (source, dest, dest_location), moves in by_route.items():
            picking_type = dest.sudo()._program_type('planning')
            picking = Picking.create({
                'picking_type_id': picking_type.id,
                'location_id': source.lot_stock_id.id, 'location_dest_id': dest_location.id,
                'origin': '%s: %s → %s' % (self.origin or 'Planning', source.name, dest.name),
                'move_ids': [(0, 0, {
                    'name': line.product_id.display_name, 'product_id': line.product_id.id,
                    'product_uom_qty': qty, 'product_uom': line.product_id.uom_id.id,
                    'location_id': source.lot_stock_id.id, 'location_dest_id': dest_location.id,
                    'picking_type_id': picking_type.id,
                }) for line, qty in moves],
            })
            picking.action_confirm()
            picking.action_assign()
            source_lines = self.env['planning.line'].concat(*[line.source_line_ids for line, _qty in moves])
            source_lines.sudo().with_context(planning_sync=True).write({'supply_picking_ids': [(4, picking.id)]})
            products = self.env['monthly.planning.product'].concat(*[line.source_product_ids for line, _qty in moves])
            products.sudo().with_context(planning_sync=True).write({'supply_picking_ids': [(4, picking.id)]})
            for plan in source_lines.plan_id | products.plan_id:
                plan.sudo().message_post(body=_('Stock transferred from %(origin)s: %(picking)s',
                                                origin=source.display_name, picking=picking._get_html_link()))
            pickings |= picking
        return pickings

    def action_confirm(self):
        self.ensure_one()
        lines = self.line_ids.filtered(lambda l: l.product_id and l.order_qty > 0)
        transfers = self.line_ids.filtered(lambda l: l.product_id and l.transfer_qty > 0)
        if not lines and not transfers:
            raise ValidationError(_('Nothing to order or transfer: the stock on hand covers the demand, '
                                    'or Order Qty and Transfer Qty are zero.'))
        negative = self.line_ids.filtered(lambda l: l.order_qty < 0 or l.transfer_qty < 0)
        if negative:
            raise ValidationError(_('Order Qty and Transfer Qty cannot be negative.'))
        today = fields.Date.context_today(self)
        backdated = lines.filtered(lambda l: l.date_required and l.date_required < today)
        if backdated:
            raise ValidationError(_('"Required By" is in the past for:\n%s\nSet it to today or later.',
                                    '\n'.join('• %s (%s)' % (l.product_id.display_name, l.date_required)
                                              for l in backdated)))
        Requisition = self.env['purchase.requisition']
        if lines and not Requisition.check_access_rights('create', raise_exception=False):
            raise UserError(_('Creating a Purchase Requisition needs the Purchase rights to create requisitions: '
                              'ask your administrator.'))
        pickings = self._create_supply_transfers(transfers)
        if not lines:
            return {'type': 'ir.actions.act_window', 'name': _('Transfers'), 'res_model': 'stock.picking',
                    'view_mode': 'tree,form', 'domain': [('id', 'in', pickings.ids)], 'target': 'current'}
        dates = [l.date_required for l in lines if l.date_required]
        vals = {'origin': '%s%s' % (self.origin or 'Planning', _(' (Difference)') if self.mode == 'difference' else '')}
        if 'date_start' in Requisition._fields:
            vals['date_start'] = datetime.combine(min(dates) if dates else today, dtime.min)
        if 'date_end' in Requisition._fields:
            vals['date_end'] = datetime.combine(max(dates) if dates else today, dtime.max)
        requisition = Requisition.create(vals)
        RequisitionLine = self.env['purchase.requisition.line']
        no_vendor = []
        for line in lines:
            # the quantities are in the product's stock unit
            line_vals = {'requisition_id': requisition.id, 'product_id': line.product_id.id,
                         'product_qty': line.order_qty}
            uom = line.product_id.uom_id
            if 'product_uom_id' in RequisitionLine._fields:
                line_vals['product_uom_id'] = uom.id
            if 'date_required' in RequisitionLine._fields and line.date_required:
                line_vals['date_required'] = line.date_required
            if 'price_unit' in RequisitionLine._fields:
                line_vals['price_unit'] = line.price_unit
            RequisitionLine.create(line_vals)
            if not line.product_id.seller_ids:
                no_vendor.append(line.product_id.display_name)
        # the history of requisitions stays on each plan line
        lines.mapped('source_line_ids').write({
            'purchase_requisition_id': requisition.id, 'purchase_requisition_ids': [(4, requisition.id)]})
        products = lines.mapped('source_product_ids')
        products.sudo().with_context(planning_sync=True).write({'purchase_requisition_ids': [(4, requisition.id)]})
        for plan in products.plan_id:
            plan.sudo().message_post(body=_('Purchase Requisition %s', requisition._get_html_link()))
        if no_vendor:
            requisition.message_post(body=_('No vendor configured yet for: %s', ', '.join(no_vendor)))
        return {'type': 'ir.actions.act_window', 'name': _('Purchase Requisition'),
                'res_model': 'purchase.requisition', 'res_id': requisition.id, 'view_mode': 'form',
                'target': 'current'}


class MonthlyPlanningPrWizardLine(models.TransientModel):
    _name = 'monthly.planning.pr.wizard.line'
    _description = 'Purchase Requisition Wizard Line'

    wizard_id = fields.Many2one('monthly.planning.pr.wizard', required=True, ondelete='cascade')
    product_id = fields.Many2one('product.product')
    uom_id = fields.Many2one('uom.uom', string='UoM')
    demand_qty = fields.Float('Demand Qty')
    already_ordered_qty = fields.Float('Already Ordered Qty',
                                       help='Requested already by the requisitions of these lines (Difference).')
    warehouse_id = fields.Many2one('stock.warehouse', string='Warehouse')
    location_id = fields.Many2one('stock.location', string='Needed At',
                                  help='Where the goods transferred from other warehouses go.')
    on_hand_qty = fields.Float('Free Here', digits='Product Unit of Measure',
                               help='On hand and not reserved in the warehouse of the lines: used first.')
    need_qty = fields.Float('Forecast', digits='Product Unit of Measure',
                            help='Demand (less Already Ordered) not covered by the stock here.')
    available_elsewhere_qty = fields.Float(
        'Spare Elsewhere', digits='Product Unit of Measure',
        help="Free in the other warehouses after their own planned demand.")
    transfer_qty = fields.Float('Transfer Qty', digits='Product Unit of Measure',
                                help='Brought from the other warehouses with spare stock (largest first).')
    order_qty = fields.Float('Order Qty', digits='Product Unit of Measure', help='To purchase: Short − Transfer Qty.')

    @api.onchange('transfer_qty')
    def _onchange_transfer_qty(self):
        for line in self:
            line.transfer_qty = min(max(line.transfer_qty, 0.0), line.need_qty, line.available_elsewhere_qty)
            line.order_qty = max(line.need_qty - line.transfer_qty, 0.0)
    date_required = fields.Date('Required By')
    price_unit = fields.Float('Unit Price')
    source_line_ids = fields.Many2many('planning.line', string='Plan Lines')
    source_product_ids = fields.Many2many('monthly.planning.product', string='Plan Products')
    mode = fields.Selection(related='wizard_id.mode')

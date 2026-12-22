from datetime import datetime, time as dtime

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class MonthlyPlanningPrWizard(models.TransientModel):
    _name = 'monthly.planning.pr.wizard'
    _description = 'Generate Purchase Requisition from a Consolidated Plan'

    origin = fields.Char(string='Source', default='Planning')
    line_ids = fields.One2many('monthly.planning.pr.wizard.line', 'wizard_id', string='Products')
    mode = fields.Selection([('full', 'Full Demand'), ('difference', 'Difference Only')], string='Mode',
                            default='full', required=True)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if self.env.context.get('planning_product_ids'):
            return self._defaults_from_products(res)
        return res

    def _defaults_from_products(self, res):
        """A consolidated plan: per product, its approved quantity (the
        requested total before the HOD), less the free stock of the
        warehouses its goods can leave from (after what the other approved
        plans still have to send), less what was already ordered
        (Difference): the rest is purchased."""
        mode = self.env.context.get('default_mode') or 'full'
        res['mode'] = mode
        lines = self.env['monthly.planning.product'].browse(self.env.context['planning_product_ids']).filtered(
            lambda l: l.plan_id.plan_kind == 'consolidated' and (l.approved_qty or l.requested_qty) > 0)
        if mode == 'full':
            linked = lines.filtered(lambda l: l.purchase_requisition_ids or l.supply_picking_ids)
            if linked:
                raise ValidationError(_(
                    'These products already have a Purchase Requisition (or a supply transfer): %s. '
                    'Use "Difference" to top them up.', ', '.join(linked.product_id.sudo().mapped('display_name'))))
        today = fields.Date.context_today(self)
        wiz_lines, used = [], {}
        # the plan's products may lie outside the planner's product categories: read them as superuser
        for line in lines.sorted(lambda l: l.product_id.sudo().display_name or ''):
            plan, product = line.plan_id.sudo(), line.product_id.sudo()
            demand = line.approved_qty or line.requested_qty
            free = self._spare(product, plan, used)
            covered = min(free, demand)
            used[product.id] = used.get(product.id, 0.0) + covered
            already = 0.0
            if mode == 'difference':
                for pr in line.purchase_requisition_ids:
                    already += sum(pr.line_ids.filtered(lambda l: l.product_id == product).mapped('product_qty'))
            need = max(demand - covered - already, 0.0)
            wiz_lines.append((0, 0, {
                'product_id': product.id, 'uom_id': product.uom_id.id,
                'demand_qty': demand, 'already_ordered_qty': already,
                'on_hand_qty': covered, 'need_qty': need, 'order_qty': need,
                'date_required': max(plan.from_date, today), 'price_unit': product.standard_price,
                'source_product_ids': [(6, 0, line.ids)],
            }))
        res['line_ids'] = wiz_lines
        return res

    # ── stock ───────────────────────────────────────────────────────────────
    @api.model
    def _spare(self, product, plan, used):
        """Free (on hand, not reserved) in the warehouses the plan's goods can
        leave from, less what the other approved plans still have to send (not
        transferred yet), less what this wizard already counted. Read as
        superuser: a planner sees every warehouse's stock figure."""
        warehouses = plan._supply_warehouses()
        if not warehouses:
            return 0.0
        free = product.with_context(warehouse=warehouses.ids).free_qty
        planned = sum(self.env['monthly.planning.product'].sudo().search([
            ('product_id', '=', product.id), ('plan_kind', '=', 'location'), ('plan_id.state', '=', 'approved'),
            ('plan_id.consolidated_id', '!=', plan.id)]).mapped('remaining_qty'))
        return max(free - planned - used.get(product.id, 0.0), 0.0)

    def action_confirm(self):
        self.ensure_one()
        lines = self.line_ids.filtered(lambda l: l.product_id and l.order_qty > 0)
        if not lines:
            raise ValidationError(_('Nothing to order: the free stock covers the demand, or Order Qty is zero.'))
        if self.line_ids.filtered(lambda l: l.order_qty < 0):
            raise ValidationError(_('Order Qty cannot be negative.'))
        today = fields.Date.context_today(self)
        backdated = lines.filtered(lambda l: l.date_required and l.date_required < today)
        if backdated:
            raise ValidationError(_('"Required By" is in the past for:\n%s\nSet it to today or later.',
                                    '\n'.join('• %s (%s)' % (l.product_id.sudo().display_name, l.date_required)
                                              for l in backdated)))
        Requisition = self.env['purchase.requisition']
        if lines and not Requisition.check_access_rights('create', raise_exception=False):
            raise UserError(_('Creating a Purchase Requisition needs the Purchase rights to create requisitions: '
                              'ask your administrator.'))
        dates = [l.date_required for l in lines if l.date_required]
        vals = {'origin': '%s%s' % (self.origin or 'Planning', _(' (Difference)') if self.mode == 'difference' else '')}
        if 'date_start' in Requisition._fields:
            vals['date_start'] = datetime.combine(min(dates) if dates else today, dtime.min)
        if 'date_end' in Requisition._fields:
            vals['date_end'] = datetime.combine(max(dates) if dates else today, dtime.max)
        requisition = Requisition.create(vals)
        # the rights were checked above; the products may lie outside the planner's categories
        RequisitionLine = self.env['purchase.requisition.line'].sudo()
        no_vendor = []
        for line in lines:
            # the quantities are in the product's stock unit
            line_vals = {'requisition_id': requisition.id, 'product_id': line.product_id.id,
                         'product_qty': line.order_qty}
            uom = line.product_id.sudo().uom_id
            if 'product_uom_id' in RequisitionLine._fields:
                line_vals['product_uom_id'] = uom.id
            if 'date_required' in RequisitionLine._fields and line.date_required:
                line_vals['date_required'] = line.date_required
            if 'price_unit' in RequisitionLine._fields:
                line_vals['price_unit'] = line.price_unit
            RequisitionLine.create(line_vals)
            if not line.product_id.sudo().seller_ids:
                no_vendor.append(line.product_id.sudo().display_name)
        # the history of requisitions stays on each plan line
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
                                       help='Requested already by the requisitions of this plan (Difference).')
    on_hand_qty = fields.Float('Free in Stores', digits='Product Unit of Measure',
                               help='Free stock in the warehouses the goods can leave from, after what the other '
                                    'approved plans still have to send: used first.')
    need_qty = fields.Float('Short', digits='Product Unit of Measure',
                            help='Demand (less Already Ordered) not covered by the free stock.')
    order_qty = fields.Float('Order Qty', digits='Product Unit of Measure', help='To purchase (Short by default).')
    date_required = fields.Date('Required By')
    price_unit = fields.Float('Unit Price')
    source_product_ids = fields.Many2many('monthly.planning.product', string='Plan Products')
    mode = fields.Selection(related='wizard_id.mode')

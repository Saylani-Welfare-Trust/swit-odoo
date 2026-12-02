from datetime import datetime, time as dtime

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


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
        line_ids = self.env.context.get('planning_line_ids')
        if not line_ids:
            return res
        mode = self.env.context.get('default_mode') or 'full'
        res['mode'] = mode
        lines = self.env['planning.line'].browse(line_ids).filtered(
            lambda l: l.kind == 'goods' and l.status == 'planned' and l.product_id)
        res['planning_line_ids'] = [(6, 0, lines.ids)]
        if mode == 'full':
            linked = lines.filtered('purchase_requisition_ids')
            if linked:
                raise ValidationError(_(
                    'These lines already have a Purchase Requisition:\n\n%s\n\nUse "Difference" to top them up.',
                    '\n'.join('• %s: %s' % (l.display_name, ', '.join(l.purchase_requisition_ids.mapped('name')))
                              for l in linked)))
        aggregated = {}
        for line in lines:
            entry = aggregated.setdefault(line.product_id.id, {
                'product': line.product_id, 'demand': 0.0, 'date': line.date, 'lines': self.env['planning.line'],
                'warehouses': self.env['stock.warehouse']})
            entry['demand'] += line.quantity
            entry['date'] = min(entry['date'], line.date)
            entry['lines'] |= line
            entry['warehouses'] |= line.warehouse_id
        wiz_lines = []
        for entry in aggregated.values():
            product = entry['product']
            # on hand in the warehouses of the lines
            on_hand = sum(product.with_context(location=wh.lot_stock_id.id).qty_available
                          for wh in entry['warehouses'] if wh.lot_stock_id)
            already = 0.0
            if mode == 'difference':
                for pr in entry['lines'].mapped('purchase_requisition_ids'):
                    already += sum(pr.line_ids.filtered(lambda l: l.product_id == product).mapped('product_qty'))
            demand = max(entry['demand'] - already, 0.0) if mode == 'difference' else entry['demand']
            wiz_lines.append((0, 0, {
                'product_id': product.id, 'uom_id': (product.uom_po_id or product.uom_id).id,
                'demand_qty': entry['demand'], 'already_ordered_qty': already, 'on_hand_qty': on_hand,
                'order_qty': max(demand - on_hand, 0.0), 'date_required': entry['date'],
                'price_unit': product.standard_price, 'source_line_ids': [(6, 0, entry['lines'].ids)],
            }))
        res['line_ids'] = wiz_lines
        return res

    def action_confirm(self):
        self.ensure_one()
        lines = self.line_ids.filtered(lambda l: l.product_id and l.order_qty > 0)
        if not lines:
            raise ValidationError(_('Nothing to order: the stock on hand covers the demand, or Order Qty is zero.'))
        today = fields.Date.context_today(self)
        backdated = lines.filtered(lambda l: l.date_required and l.date_required < today)
        if backdated:
            raise ValidationError(_('"Required By" is in the past for:\n%s\nSet it to today or later.',
                                    '\n'.join('• %s (%s)' % (l.product_id.display_name, l.date_required)
                                              for l in backdated)))
        Requisition = self.env['purchase.requisition']
        if not Requisition.check_access_rights('create', raise_exception=False):
            raise UserError(_('Creating a Purchase Requisition needs the Purchase rights to create requisitions: '
                              'ask your administrator.'))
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
            line_vals = {'requisition_id': requisition.id, 'product_id': line.product_id.id,
                         'product_qty': line.order_qty}
            uom = line.uom_id or line.product_id.uom_po_id or line.product_id.uom_id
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
        self.line_ids.mapped('source_line_ids').write({
            'purchase_requisition_id': requisition.id, 'purchase_requisition_ids': [(4, requisition.id)]})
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
    on_hand_qty = fields.Float('On Hand Qty')
    order_qty = fields.Float('Order Qty')
    date_required = fields.Date('Required By')
    price_unit = fields.Float('Unit Price')
    source_line_ids = fields.Many2many('planning.line', string='Plan Lines')
    mode = fields.Selection(related='wizard_id.mode')

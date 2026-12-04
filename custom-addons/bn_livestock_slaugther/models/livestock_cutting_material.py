from odoo import _, models, fields, api
from odoo.exceptions import ValidationError
from odoo.tools import float_compare


state_selection = [
    ('not_received', 'Not Received'),
    ('received', 'Received'),
    ('in_progress', 'In Progress'),
    ('done', 'Done')
]


class LivestockCuttingMaterial(models.Model):
    _name = 'livestock.cutting.material'
    _description = "Livestock Cutting Material"
    _inherit = ["mail.thread", "mail.activity.mixin"]


    product_id = fields.Many2one('product.product', string="Product")
    livestock_slaughter_id = fields.Many2one('livestock.slaugther', string='Livestock Slaughter', copy=False)
    # where the animal is cut, and where its meat / other products go: locations
    # marked Is Cutting / Is Meat / Is Goat Location (a warehouse may hold several)
    cutting_location_id = fields.Many2one(
        'stock.location', string='Cutting Location', copy=False, domain="[('is_cutting_location', '=', True)]")
    meat_location_id = fields.Many2one(
        'stock.location', string='Meat Location', copy=False, domain="[('is_meat_location', '=', True)]",
        help="Where Send to Goat and Meat puts the meat products.")
    goat_location_id = fields.Many2one(
        'stock.location', string='Goat Location', copy=False, domain="[('is_goat_location', '=', True)]",
        help="Where Send to Goat and Meat puts the other cut products.")
    # the warehouse the animal is cut in: of its cutting location
    warehouse_id = fields.Many2one('stock.warehouse', string='Warehouse', copy=False,
                                   compute='_compute_warehouse_id', store=True, readonly=True)

    @api.depends('cutting_location_id')
    def _compute_warehouse_id(self):
        for record in self:
            record.warehouse_id = record.cutting_location_id.warehouse_id or record.warehouse_id

    @api.onchange('cutting_location_id')
    def _onchange_cutting_location_id(self):
        warehouse = self.cutting_location_id.warehouse_id
        Location = self.env['stock.location']
        for field, role in (('meat_location_id', 'is_meat_location'), ('goat_location_id', 'is_goat_location')):
            if warehouse and (not self[field] or self[field].warehouse_id != warehouse):
                self[field] = Location._single_role_location(role, warehouse)

    def _fill_default_locations(self):
        """Empty locations get the only one of their role: the cutting location of
        the slaughter record or of its warehouse, and the Meat / Goat locations
        of the cutting location's warehouse."""
        Location = self.env['stock.location']
        for record in self.sudo():
            if not record.cutting_location_id:
                record.cutting_location_id = record.livestock_slaughter_id.cutting_location_id or \
                    Location._single_role_location('is_cutting_location', record._livestock_warehouse())
            warehouse = record.cutting_location_id.warehouse_id
            if not record.meat_location_id:
                record.meat_location_id = Location._single_role_location('is_meat_location', warehouse)
            if not record.goat_location_id:
                record.goat_location_id = Location._single_role_location('is_goat_location', warehouse)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._fill_default_locations()
        return records

    def _required_location(self, field):
        self.ensure_one()
        if not self[field]:
            self._fill_default_locations()
        if not self[field]:
            raise ValidationError(_("Choose the %(field)s of %(record)s.",
                                    field=self._fields[field].string, record=self.name or self.code))
        return self[field]
    currency_id = fields.Many2one('res.currency', 'Currency', default=lambda self: self.env.company.currency_id.id)

    name = fields.Char(related='product_id.name', string="Product Name")
    code = fields.Char(related='product_id.default_code', string="Product Code", store=True)

    quantity = fields.Integer('Quantity', default=1)

    price = fields.Monetary('Price', currency_field='currency_id', default=0)

    state = fields.Selection(selection=state_selection, string="State", default='not_received')
    # each stock step is done once (Update Inventory, then Send to Goat & Meat)
    inventory_updated = fields.Boolean('Inventory Updated', readonly=True, copy=False)
    # Update Inventory: the animal goes to Production at its value, the cut
    # products come from there with that value shared out (Cost Share)
    animal_value = fields.Monetary('Animal Value', currency_field='currency_id', readonly=True, copy=False,
                                   help="The stock value of the animal, shared over the cut products.")
    split_move_ids = fields.Many2many('stock.move', 'livestock_cutting_material_split_move_rel',
                                      'material_id', 'move_id', string='Split Stock Moves', readonly=True, copy=False)
    split_move_count = fields.Integer(compute='_compute_split_move_count')

    @api.depends('split_move_ids')
    def _compute_split_move_count(self):
        for record in self:
            record.split_move_count = len(record.split_move_ids)

    def action_view_split_moves(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Stock Moves of %s', self.name or self.code),
            'res_model': 'stock.move', 'view_mode': 'tree,form',
            'domain': [('id', 'in', self.split_move_ids.ids)], 'context': {'create': False},
        }
    materials_sent = fields.Boolean('Materials Sent', readonly=True, copy=False)

    start_time = fields.Datetime('Start Time')

    end_time = fields.Datetime('End Time')

    total_time = fields.Char('Total Time (H:M:S)', compute='_compute_total_time', store=True)

    livestock_cutting_material_line_ids = fields.One2many('livestock.cutting.material.line', 'livestock_cutting_material_id', string='Livestock Cutting Material Lines')

    on_hand_qty = fields.Float(
        string='On Hand',
        compute='_compute_on_hand_qty', compute_sudo=True
    )

    @api.depends('product_id')
    def _compute_on_hand_qty(self):
        for line in self:
            line.on_hand_qty = line.product_id.qty_available if line.product_id else 0.0

    def _get_product_bom(self):
        self.ensure_one()
        return self._bom_for_product(self.product_id)

    @api.model
    def _bom_for_product(self, product):
        """The BOM of ``product``: of the variant itself, else of its template."""
        bom_model = self.env['mrp.bom']
        if not product:
            return bom_model
        bom = bom_model.search([
            ('product_id', '=', product.id),
        ], order='sequence, id', limit=1)
        if not bom:
            bom = bom_model.search([
                ('product_tmpl_id', '=', product.product_tmpl_id.id),
                ('product_id', '=', False),
            ], order='sequence, id', limit=1)
        return bom

    def _populate_bom_lines(self, livestock_slaughter=False):
        for material in self:
            bom = material._get_product_bom()
            lines = [(5, 0, 0)]
            if bom:
                for bom_line in bom.bom_line_ids.filtered('product_id'):
                    lines.append((0, 0, {
                        'livestock_slaughter_id': livestock_slaughter.id if livestock_slaughter else False,
                        'product_id': bom_line.product_id.id,
                        'quantity': (bom_line.product_qty / bom.product_qty) * material.quantity
                        if bom.product_qty else bom_line.product_qty,
                    }))
            if material.id:
                material.write({'livestock_cutting_material_line_ids': lines})
            else:
                material.livestock_cutting_material_line_ids = lines
            material._default_cost_shares()

    def _default_cost_shares(self):
        """Cost Share of each cut product: its cost x quantity over all of
        them (by quantity when no product has a cost); adds up to 100."""
        for material in self:
            lines = material.livestock_cutting_material_line_ids
            if not lines:
                continue
            weights = [line.quantity * line.product_id.standard_price for line in lines]
            if not sum(weights):
                weights = [line.quantity for line in lines]
            total = sum(weights) or len(lines)
            shares = [round(100.0 * (weight or (0 if sum(weights) else 1)) / total, 2) for weight in weights]
            shares[-1] = round(100.0 - sum(shares[:-1]), 2)
            for line, share in zip(lines, shares):
                line.cost_share = share

    @api.depends('start_time', 'end_time')
    def _compute_total_time(self):
        for rec in self:
            if rec.start_time and rec.end_time:
                duration = rec.end_time - rec.start_time
                total_seconds = int(duration.total_seconds())
                hours = total_seconds // 3600
                minutes = (total_seconds % 3600) // 60
                seconds = total_seconds % 60

                rec.total_time = f"{hours:02}:{minutes:02}:{seconds:02}"
            else:
                rec.total_time = "00:00:00"


    def action_confirm(self):
        for record in self:
            if record.state == 'not_received':
                record.state = 'received'
                if record.livestock_slaughter_id and record.livestock_slaughter_id.state == 'cutting':
                    record.livestock_slaughter_id.state = 'material_request'

    def _stock_move(self, product, qty, source, destination, price_unit=None):
        """Move ``qty`` of ``product`` with a validated stock move (traceable and
        valued), refusing when the source location does not have it."""
        self.ensure_one()
        if qty <= 0:
            return self.env['stock.move']
        # the button is the Livestock group's: the stock step itself is done as superuser
        # only with Stop Negative Stock: otherwise stock may go below zero
        if source.usage == 'internal' and (source.company_id or self.env.company).stop_negative_stock:
            available = product.sudo().with_context(location=source.id).qty_available
            if available < qty:
                raise ValidationError(
                    "Not enough %s in %s (%s available, need %s)."
                    % (product.display_name, source.display_name, available, qty))
        move = self.env['stock.move'].sudo().create({
            'name': '%s: %s' % (self.code or self.name or 'Livestock', product.display_name),
            'origin': self.name or self.code,
            'product_id': product.id,
            'product_uom': product.uom_id.id,
            'product_uom_qty': qty,
            'location_id': source.id,
            'location_dest_id': destination.id,
            'company_id': self.env.company.id,
            **({'price_unit': price_unit} if price_unit is not None else {}),
        })
        move._action_confirm()
        move._action_assign()
        move.quantity = qty
        move.picked = True
        move._action_done()
        return move

    def _livestock_warehouse(self):
        """The warehouse the animal is cut in: of its cutting location, else its
        slaughter record's, else its Branch / Site's."""
        self.ensure_one()
        if self.cutting_location_id.warehouse_id:
            return self.cutting_location_id.warehouse_id
        if self.livestock_slaughter_id:
            return self.livestock_slaughter_id._livestock_warehouse()
        try:
            return self.env['stock.warehouse']._warehouse_for(branch=self.node_id)
        except Exception:
            return self.env['stock.warehouse']

    def _cutting_location(self):
        return self._required_location('cutting_location_id')

    def action_update_inventory(self):
        """Split the animal (once): it leaves the Cutting location for
        Production at its stock value; its cut products come from Production
        into the Cutting location, valued at their Cost Share of that value."""
        for record in self:
            cutting_loc = record._cutting_location()
            if record.state != 'not_received':
                raise ValidationError(_("Inventory can only be updated before the material is received."))
            if record.inventory_updated:
                raise ValidationError(_("The inventory of %s is already updated.") % (record.name or record.code))
            lines = record.livestock_cutting_material_line_ids.filtered(lambda l: l.product_id and l.quantity > 0)
            if not record.product_id or not lines:
                raise ValidationError(_("%s needs its animal product and the cut products to split.")
                                      % (record.name or record.code))
            if any(line.cost_share < 0 for line in lines) or \
                    float_compare(sum(lines.mapped('cost_share')), 100.0, precision_digits=2):
                raise ValidationError(_("The Cost Shares of %(record)s add up to %(total)s%%: they must add up "
                                        "to 100%%.", record=record.name or record.code,
                                        total=round(sum(lines.mapped('cost_share')), 2)))
            animal = record.product_id
            production = animal.with_company(self.env.company).property_stock_production
            out_move = record._stock_move(animal, record.quantity, cutting_loc, production)
            value = record._move_value(out_move)
            moves = out_move
            currency = record.currency_id or self.env.company.currency_id
            left = value
            for index, line in enumerate(lines):
                share = left if index == len(lines) - 1 else currency.round(value * line.cost_share / 100.0)
                left -= share
                move = record._stock_move(line.product_id, line.quantity, production, cutting_loc,
                                          price_unit=share / line.quantity)
                line.write({'value': share, 'stock_move_id': move.id})
                moves |= move
            record.write({'inventory_updated': True, 'animal_value': value,
                          'split_move_ids': [(4, move.id) for move in moves]})
            record.message_post(body=_('Split: %(animal)s (%(value)s) into %(count)s products.',
                                       animal=animal.display_name, value=currency.format(value), count=len(lines)))
            standard = lines.product_id.filtered(lambda p: p.cost_method == 'standard')
            if standard:
                # Odoo values a Standard Price product at its standard cost, not at its share
                record.message_post(body=_(
                    'These products are costed at Standard Price, so they entered stock at their standard cost, '
                    'not at their share of the animal: %s. Use FIFO or Average Cost on their product category for '
                    'the animal\'s value to follow them.', ', '.join(standard.mapped('display_name'))))

    def _move_value(self, move):
        """The stock value a done move took out (its valuation layers), else
        its quantity at the product's cost."""
        move = move.sudo()
        if 'stock_valuation_layer_ids' in move._fields and move.stock_valuation_layer_ids:
            return abs(sum(move.stock_valuation_layer_ids.mapped('value')))
        return move.product_id.standard_price * move.quantity

    def action_send_to_goat_and_meat(self):
        """The materials go from the Cutting location to Meat (meat products) or Goat (once)."""
        for record in self:
            cutting_loc = record._required_location('cutting_location_id')
            goat_loc = record._required_location('goat_location_id')
            meat_loc = record._required_location('meat_location_id')
            if record.state != 'not_received':
                raise ValidationError("Materials can only be sent before the material is received.")
            if not record.inventory_updated:
                raise ValidationError("Update the inventory of %s first." % (record.name or record.code))
            if record.materials_sent:
                raise ValidationError("The materials of %s are already sent." % (record.name or record.code))
            for material in record.livestock_cutting_material_line_ids:
                product = material.product_id
                target_loc = meat_loc if 'meat' in (product.name or '').lower() else goat_loc
                record._stock_move(product, material.quantity, cutting_loc, target_loc)
            # the last step: the request and its animal are done
            record.write({'materials_sent': True, 'state': 'done'})
            if record.livestock_slaughter_id.state in ('cutting', 'material_request'):
                record.livestock_slaughter_id.state = 'done'

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _inherit = 'stock.picking'


    user_allowed_location_ids = fields.Many2many(
        'stock.location',
        string="User Allowed Locations",
        compute='_compute_user_allowed_locations',
        store=False
    )

    @api.depends('user_id')
    def _compute_user_allowed_locations(self):
        for rec in self:
            # Clear the field
            rec.user_allowed_location_ids = [(5, 0, 0)]

            # Assign the user's allowed locations if user exists
            if rec.user_id:
                rec.user_allowed_location_ids = [(6, 0, rec.user_id.scope_location_ids.ids)]

    # ------------------------------------------------------------------
    # The storekeeper changes the Source Location of a transfer
    # ------------------------------------------------------------------
    def write(self, vals):
        moved = self.env['stock.picking']
        if vals.get('location_id'):
            moved = self.filtered(lambda p: p.state not in ('done', 'cancel') and p.location_id.id != vals['location_id'])
        if moved:
            moved._bn_check_lots_at(self.env['stock.location'].browse(vals['location_id']))
        res = super().write(vals)
        if moved:
            moved._bn_follow_source()
        return res

    def _bn_check_lots_at(self, source):
        """A serial / lot reserved on the transfer must be under the new source."""
        for line in self.move_line_ids.filtered(lambda l: l.lot_id and l.state not in ('done', 'cancel')
                                                and not l.location_id._child_of(source)):
            if not self.env['stock.quant'].sudo().search_count([
                    ('product_id', '=', line.product_id.id), ('lot_id', '=', line.lot_id.id),
                    ('location_id', 'child_of', source.id), ('quantity', '>', 0)]):
                raise UserError(_('%(lot)s of %(product)s is not in %(location)s: choose a Source Location holding '
                                  'it, or another serial / lot on the transfer.',
                                  lot=line.lot_id.name, product=line.product_id.display_name,
                                  location=source.display_name))

    def _bn_follow_source(self):
        """Odoo keeps a reservation where it was made when the Source Location of
        a transfer changes (it only warns): the goods would still leave from the
        old place. The reservation moves to the new source: a serial / lot to
        where it is under the new source (refused if it isn't there), other
        goods reserved again from the new source's stock."""
        to_assign = self.env['stock.move']
        for picking in self:
            source = picking.location_id
            for move in picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
                outside = move.move_line_ids.filtered(lambda line: not line.location_id._child_of(source))
                if not outside:
                    continue
                for line in outside.filtered('lot_id'):
                    quant = self.env['stock.quant'].sudo().search([
                        ('product_id', '=', line.product_id.id), ('lot_id', '=', line.lot_id.id),
                        ('location_id', 'child_of', source.id), ('quantity', '>', 0)], limit=1)
                    if not quant:
                        raise UserError(_('%(lot)s of %(product)s is not in %(location)s: choose a Source Location '
                                          'holding it, or another %(lot_label)s on the transfer.',
                                          lot=line.lot_id.name, product=line.product_id.display_name,
                                          location=source.display_name, lot_label=_('Lot / Serial')))
                    line.location_id = quant.location_id
                plain = outside.filtered(lambda line: not line.lot_id)
                if plain:
                    plain.unlink()
                    to_assign |= move
        if to_assign:
            to_assign._action_assign()

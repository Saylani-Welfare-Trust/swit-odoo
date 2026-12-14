from odoo import _, api, models, fields
from odoo.exceptions import UserError


# What makes an order come into livestock: it gets paid (status), its lines
# change, or its cheque changes (a cleared cheque is handled by pos.cheque).
# Any other write (Shariah sync flag, DN #, notes ...) leaves livestock alone:
# else every write re-made the records of old orders, one search per order.
ORDER_LIVESTOCK_FIELDS = {'state', 'lines', 'pos_cheque_id'}
LINE_LIVESTOCK_FIELDS = {'product_id', 'qty', 'price_unit', 'price_subtotal', 'price_subtotal_incl'}


class POSOrder(models.Model):
    _inherit = 'pos.order'

    dn_number = fields.Char(string='DN Number', copy=False)

    def _assign_pos_order_seq(self):
        """The DN # is stored on the order (DN Number, and Source Document unless
        it already names the request a program order was made for: welfare,
        medical equipment, qurbani ...) when the order gets its receipt number:
        when it is paid, on the POS or later in the backend. An order saved
        before it is paid has none yet, never one ending in 0000."""
        super()._assign_pos_order_seq()
        for order in self.sudo().filtered(lambda o: o.pos_order_seq and not o.dn_number):
            dn_number = order._dn_number()
            vals = {'dn_number': dn_number}
            if not order.source_document:
                vals['source_document'] = dn_number
            order.write(vals)

    def _get_livestock_department_vals(self, product):
        product_markers = ' '.join(filter(None, [
            product.display_name,
            product.default_code,
            product.product_tmpl_id.name,
            product.categ_id.complete_name,
        ])).lower()

        if 'goat' in product_markers:
            return {'is_goat_depart': True}
        if 'cow' in product_markers:
            return {'is_meat_depart': True}
        if 'chicken' in product_markers:
            return {'is_chicken_depart': True}
        return {}

    def _paid_dhs(self):
        """The Donation Home Service this order pays: the POS gives the order its
        number as Source Document, and links it to the order once saved."""
        self.ensure_one()
        domain = [('pos_order_id', '=', self.id)]
        if self.source_document:
            domain = ['|', ('name', '=', self.source_document)] + domain
        return self.env['donation.home.service'].sudo().search(domain)

    def _create_livestock_slaughter_records(self):
        slaughter_obj = self.env['livestock.slaugther'].sudo()

        for order in self:
            if order.state not in ('paid', 'done', 'invoiced'):
                continue

            # Cash payments fall into livestock right away. Cheque and direct
            # deposit payments (both tracked through pos.cheque/cheque_state)
            # only do so once they are cleared - a bounced or cancelled
            # payment never reaches livestock.
            if order.pos_cheque_id and order.cheque_state != 'clear':
                continue

            livestock_lines = order.lines.filtered(
                lambda line: line.product_id.is_livestock and line.qty > 0
            )
            services = self.env['donation.home.service']
            if livestock_lines:
                # an order paying a Donation Home Service: the service makes the
                # records of its own products once Paid (donation.home.service)
                services = order._paid_dhs()
                service_products = services.donation_home_service_line_ids.product_id
                livestock_lines = livestock_lines.filtered(lambda line: line.product_id not in service_products)
            if not livestock_lines:
                continue

            if not order.dn_number and order.pos_order_seq:
                dn_number = order._dn_number()
                vals = {'dn_number': dn_number}
                # an order paying a Donation Home Service keeps its number as Source Document
                if not services:
                    vals['source_document'] = dn_number
                order.write(vals)

            reference = order.source_document or order.dn_number

            for line in livestock_lines:
                vals = {
                    'product_id': line.product_id.id,
                    'donee_id': order.partner_id.id,
                    'pos_order_id': order.id,
                    'ref': reference,
                }
                vals.update(order._get_livestock_department_vals(line.product_id))
                total = line.price_subtotal_incl or line.price_subtotal or line.price_unit * line.qty
                slaughter_obj._create_for_source('pos_order_line_id', line, line.qty, total, vals)

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        orders._create_livestock_slaughter_records()
        return orders

    def _bn_reverse_programs(self, reason):
        """Its payment taken back: the animals it bought (lines of the order,
        not of a Home Service) are removed while none is in livestock yet."""
        res = super()._bn_reverse_programs(reason)
        records = self.env['livestock.slaugther'].sudo().search(
            [('pos_order_id', 'in', self.ids), ('pos_order_line_id', '!=', False)])
        started = records.filtered(lambda r: r.state != 'not_received')
        if started:
            raise UserError(_(
                'The payment cannot be taken back: the animals it bought are already in livestock (%s).',
                ', '.join(started.mapped('name'))))
        records.unlink()
        return res

    def write(self, vals):
        result = super().write(vals)
        if ORDER_LIVESTOCK_FIELDS & set(vals):
            self._create_livestock_slaughter_records()
        return result


class POSOrderLine(models.Model):
    _inherit = 'pos.order.line'

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.mapped('order_id')._create_livestock_slaughter_records()
        return lines

    def write(self, vals):
        result = super().write(vals)
        if LINE_LIVESTOCK_FIELDS & set(vals):
            self.mapped('order_id')._create_livestock_slaughter_records()
        return result
from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare

# set while a bill delivers the goods of its prescription: the location they leave from
MEDICAL_DELIVERY = 'bn_medical_delivery_location_id'


class PosOrder(models.Model):
    _inherit = 'pos.order'

    medical_prescription_id = fields.Many2one(
        'medical.prescription', 'Prescription', readonly=True, copy=False, index='btree_not_null')
    # the till of the first phase: paid with the doctor chosen at the counter
    medical_doctor_id = fields.Many2one(
        'medical.doctor', 'Doctor', readonly=True, copy=False, index='btree_not_null')

    @api.model
    def _order_fields(self, ui_order):
        vals = super()._order_fields(ui_order)
        Prescription = self.env['medical.prescription'].sudo()
        prescription = Prescription.browse(int(ui_order.get('medical_prescription_id') or 0)).exists()
        vals['medical_prescription_id'] = prescription.id
        doctor = self.env['medical.doctor'].sudo().browse(int(ui_order.get('medical_doctor_id') or 0)).exists()
        vals['medical_doctor_id'] = False if prescription else doctor.id

        # an order that can't be synced is stuck in the POS: drop links to lines that don't exist anymore
        order_lines = [line[2] for line in vals.get('lines') or [] if line[2].get('medical_prescription_line_id')]
        if order_lines:
            existing = set(self.env['medical.prescription.line'].sudo().browse(
                {line['medical_prescription_line_id'] for line in order_lines}).exists().ids)
            for line in order_lines:
                if line['medical_prescription_line_id'] not in existing:
                    line['medical_prescription_line_id'] = False
        return vals

    def _process_order(self, order, draft, existing_order):
        order_id = super()._process_order(order, draft, existing_order)
        if not draft:
            pos_order = self.browse(order_id)
            if pos_order.medical_prescription_id:
                pos_order.medical_prescription_id.sudo()._mark_billed(pos_order)
            elif pos_order.medical_doctor_id:
                self.env['medical.prescription'].sudo()._create_from_till(
                    pos_order, order['data'].get('medical_note'))
        return order_id

    # ------------------------------------------------------------------
    # Stock: the bill of a prescription delivers its goods itself, at once,
    # from the prescription's location. Its refunds go back to the counter's
    # stock as any POS return.
    # ------------------------------------------------------------------

    def _bn_medical_lines(self):
        """The goods sold by the bills of prescriptions (not those shipped later: the POS ships them)"""
        bills = self.filtered(lambda order: order.medical_prescription_id and not order.shipping_date)
        return bills.lines.filtered(lambda line: line.qty > 0)

    def _bn_stock_elsewhere_lines(self):
        lines = super()._bn_stock_elsewhere_lines()
        if self.env.context.get(MEDICAL_DELIVERY):
            return lines
        return lines | self._bn_medical_lines()

    def _create_order_picking(self):
        super()._create_order_picking()
        self._bn_medical_deliver()

    def _bn_medical_deliver(self):
        """The goods of a prescription's bill leave at once from the prescription's location (where its
        approval found them) to the patient, validated: their stock valuation is posted now, and the
        closing of the session books their cost as for any delivery of a POS order (it is the bill's).
        Once per bill. Left Ready when it can't be validated (e.g. no stock): the prescription says so."""
        for order in self.sudo():
            picking_type = order.config_id.picking_type_id
            if (not order._bn_medical_lines() or not picking_type
                    or order.picking_ids.filtered('medical_prescription_id')):
                continue
            prescription = order.medical_prescription_id
            source = prescription._stock_location() or picking_type.default_location_src_id
            # the lines in this context too: the POS leaves them out of its own deliveries otherwise
            order = order.with_company(order.company_id).with_context(**{MEDICAL_DELIVERY: source.id})
            lines = order._bn_medical_lines()
            destination = (order.partner_id.property_stock_customer or picking_type.default_location_dest_id
                           or order.env['stock.warehouse']._get_partner_locations()[0])
            pickings = order.env['stock.picking']._create_picking_from_pos_order_lines(
                destination.id, lines, picking_type, order.partner_id)
            if not pickings:
                continue
            pickings.write({
                'pos_session_id': order.session_id.id,
                'pos_order_id': order.id,
                'origin': order.name,
                'medical_prescription_id': prescription.id,
            })
            waiting = pickings.filtered(lambda picking: picking.state != 'done')
            if waiting:
                prescription.message_post(body=_(
                    "The delivery %(pickings)s of bill %(order)s couldn't be validated: check the stock at "
                    "%(location)s, then validate it in Inventory.",
                    pickings=', '.join(waiting.mapped('name')), order=order.name, location=source.display_name))

    def _bn_check_stock(self):
        """Stop Negative Stock: a bill takes its goods from its prescription's location, not the counter's:
        they must still be free there when it comes in."""
        super()._bn_check_stock()
        for order in self:
            lines = order._bn_medical_lines().filtered(lambda line: line.product_id.type == 'product')
            if (not lines or not order.company_id.stop_negative_stock
                    or order.picking_ids.filtered('medical_prescription_id')):
                continue
            location = (order.medical_prescription_id.sudo()._stock_location()
                        or order.config_id.picking_type_id.default_location_src_id)
            if not location:
                continue
            wanted = defaultdict(float)
            for line in lines:
                wanted[line.product_id] += line.qty
            products = lines.product_id
            # free there (on hand, not reserved), less what open sessions sold there without moving it yet;
            # read again: the stock may have changed earlier in this request (not every change resets it)
            stock = products.sudo().with_context(location=location.id)
            stock.invalidate_recordset(['free_qty'])
            free = {product.id: product.free_qty for product in stock}
            pending = self._bn_pending_qty(products, location, exclude_orders=order)
            details = []
            for product, qty in wanted.items():
                left = free.get(product.id, 0.0) - pending.get(product.id, 0.0)
                if float_compare(qty, left, precision_rounding=product.uom_id.rounding) > 0:
                    details.append(_('%(product)s at %(location)s: %(left)s %(unit)s left, %(wanted)s %(unit)s sold',
                                     product=product.display_name, location=location.display_name,
                                     left=round(left, 4), wanted=round(qty, 4), unit=product.uom_id.name))
            if details:
                raise UserError(_('%(order)s: not enough stock (Stop Negative Stock is on).\n\n%(lines)s',
                                  order=order.pos_reference or order.name,
                                  lines='\n'.join('• %s' % detail for detail in details)))

    def _export_for_ui(self, order):
        result = super()._export_for_ui(order)
        result['medical_prescription_id'] = order.medical_prescription_id.id
        result['medical_prescription_name'] = order.medical_prescription_id.sudo().name or False
        result['medical_doctor_id'] = order.medical_doctor_id.id
        result['medical_doctor_name'] = (
            order.medical_doctor_id.sudo().name or order.medical_prescription_id.sudo().doctor_id.name or False)
        if order.medical_doctor_id:
            result['medical_till_name'] = self.env['medical.prescription'].sudo().search(
                [('intake_order_id', '=', order.id)], limit=1).name or False
        return result


    def _bn_reverse_programs(self, reason):
        """Its payment taken back (cheque cancelled before deposit): the
        prescription it billed is to be billed again, the one its till made
        is cancelled while still a draft."""
        res = super()._bn_reverse_programs(reason)
        Prescription = self.env['medical.prescription'].sudo()
        for order in self.sudo():
            Prescription.search([('pos_order_id', '=', order.id), ('state', '=', 'billed')]).write({
                'state': 'approved', 'pos_order_id': False, 'pos_reference': False, 'billed_date': False})
            Prescription.search([('intake_order_id', '=', order.id), ('state', '=', 'draft')]).write(
                {'state': 'cancel'})
        return res


class PosOrderLine(models.Model):
    _inherit = 'pos.order.line'

    medical_prescription_line_id = fields.Many2one(
        'medical.prescription.line', 'Prescription Line', readonly=True, copy=False, index='btree_not_null')

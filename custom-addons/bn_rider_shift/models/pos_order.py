import logging

from odoo import _, api, models
from odoo.exceptions import UserError
from odoo.tools import SQL

_logger = logging.getLogger(__name__)


class POSOrder(models.Model):
    _inherit = 'pos.order'

    @api.model
    def _pos_process_products(self):
        """Donation Box collection: added by the Donation Box POS Action."""
        res = super()._pos_process_products()
        res['donation_box_product'] = ('donation_box',)
        return res

    @api.model
    def _bn_program_audit(self):
        """And the donation box collections closed by an order without a Donation Box line."""
        product = self._bn_setting_products('donation_box_product')
        self.env['rider.collection'].flush_model(['pos_order_id'])
        self.env['pos.order.line'].flush_model(['order_id', 'product_id'])
        self.env.cr.execute(SQL(
            """SELECT c.id FROM rider_collection c
                WHERE c.pos_order_id IS NOT NULL AND NOT EXISTS (
                      SELECT 1 FROM pos_order_line l
                       WHERE l.order_id = c.pos_order_id AND l.product_id = ANY(%s))""", product.ids))
        collections = self.env['rider.collection'].sudo().browse([row[0] for row in self.env.cr.fetchall()])
        for collection in collections:
            collection.pos_order_id._bn_program_note(
                collection, _('closed by this order, but the order has no Donation Box line'))
        return super()._bn_program_audit()

    @api.model
    def _process_order(self, order, draft, existing_order):
        """The donation box collection is closed once its POS order is saved
        (not from the POS before validation)."""
        order_id = super()._process_order(order, draft, existing_order)
        box_data = ((order.get('data') or {}).get('extra_data') or {}).get('donation_box')
        pos_order = self.browse(order_id)
        if not box_data or pos_order.state not in ('paid', 'done', 'invoiced') \
                or self.env['rider.collection'].sudo().search_count([('pos_order_id', '=', pos_order.id)]):
            # nothing to close, or this order already closed its box (sent twice)
            return order_id
        if not self.env['key.issuance']._can_use_pos_box():
            # the button is not shown to them: the order stays, the box is left open
            pos_order._box_not_closed(box_data, _("%s is not in Donation Box / POS Action") % self.env.user.name)
            return order_id
        KeyIssuance = self.env['key.issuance'].sudo()
        result, collection, issuance = KeyIssuance._check_donation_box(box_data)
        if result.get('status') != 'success':
            # already paid (at another counter, or offline twice) or changed meanwhile
            pos_order._box_not_closed(box_data, result.get('body'))
            return order_id
        # the collection's amount, exactly (counterfeit / foreign currency boxes: any amount)
        special = result.get('is_cfb') or result.get('is_fcb')
        if not pos_order._bn_program_check(collection, 'donation_box', None if special else collection.amount,
                                           pos_order._bn_setting_products('donation_box_product'), _('Donation Box')):
            return order_id
        try:
            with self.env.cr.savepoint():
                KeyIssuance._apply_donation_box(collection, issuance, box_data)
                pos_order._link_rider_collection(collection.id)
                # the key issuance of the box: same order, session, POS and cashier
                (issuance or KeyIssuance.search([('rider_collection_id', '=', collection.id)], limit=1))._link_pos(pos_order)
                # the receipt the donor got for this collection: the DN # of the
                # order (its receipt number is given by the server when the order
                # is saved, so the one the POS screen sent may still end in 0000)
                collection.sudo().pos_receipt_number = (
                    (pos_order.pos_order_seq and pos_order._dn_number())
                    or box_data.get('receipt_number')
                    or pos_order.pos_reference or pos_order.name)
        except Exception as error:  # the money is in: the order stays, someone settles the box
            _logger.exception("POS order %s: donation box not closed", pos_order.name)
            pos_order._box_not_closed(box_data, str(error), collection)
        return order_id

    def _bn_reverse_programs(self, reason):
        """A donation box collection is the cash counted from the box: an
        order that closed one is not undone by cancelling a cheque."""
        collections = self.env['rider.collection'].sudo().search([('pos_order_id', 'in', self.ids)])
        if collections:
            raise UserError(_(
                'This payment cannot be cancelled: its order closed the donation box collection %s. '
                'Correct the collection by hand.', ', '.join(collections.mapped('display_name'))))
        return super()._bn_reverse_programs(reason)

    def _box_not_closed(self, box_data, reason, collection=None):
        """The order paid a box that could not be closed: the order is kept and
        a note goes on the collection, so someone refunds or adjusts it."""
        self.ensure_one()
        _logger.warning("POS order %s: donation box not closed: %s", self.name, reason)
        collection = (collection or self.env['rider.collection'].sudo().browse(
            box_data.get('collection_id') or 0).exists()).sudo()
        if collection:
            collection.message_post(body=_(
                "POS order %(order)s (%(amount)s) paid box %(box)s, but the box could not be closed: "
                "%(reason)s. Refund or adjust it.",
                order=self.pos_reference or self.name, amount=self.amount_total,
                box=box_data.get('box_no') or collection.lot_id.name or '-', reason=reason or '-'))
        # listed with the other unsettled program requests (POS Orders > Program Issue)
        self._bn_program_note(collection, _('box not closed: %s') % (reason or '-'))

    def _link_rider_collection(self, collection_id):
        """Keep on the rider collection the POS order that paid it and its DN #."""
        self.ensure_one()
        collection = self.env['rider.collection'].sudo().browse(collection_id).exists()
        if collection and not collection.pos_order_id:
            collection.write({'pos_order_id': self.id, 'dn_number': self._dn_number()})

    def _dn_number(self):
        """DN # as printed on the POS receipt (bn_pos_custom_action)."""
        self.ensure_one()
        # bn_livestock_slaugther, when installed, already stores it on every order when paid
        if 'dn_number' in self._fields and self.dn_number:
            return self.dn_number
        return super()._dn_number()

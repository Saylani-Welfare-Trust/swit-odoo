import logging

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)


def _is_qurbani_product(product):
    return 'qurbani' in (product.categ_id.name or '').lower()


def _hours(value):
    """8.5 -> 08:30"""
    minutes = int(round((value or 0) * 60))
    return '%02d:%02d' % (minutes // 60, minutes % 60)


def _pos_slot(raw):
    """A slot of get_distribution_details as the POS keeps it on its line
    (the same shape as QurbaniSchedule.selectSlot)."""
    return {
        'id': raw['id'],
        'slaughter': {'location': raw['slaughter_location_id'],
                      'start': raw['slaughter_start_time'], 'end': raw['slaughter_end_time']},
        'distribution': {'location': raw['distribution_location_id'],
                         'start': raw['distribution_start_time'], 'end': raw['distribution_end_time']},
        'remaining_hissa': raw['remaining_hissa'],
        'slot_demand_id': raw['slot_demand_id'],
        'product': raw['product'],
        'day': raw['day'],
        'day_id': raw['day_id'],
    }


class POSOrder(models.Model):
    _inherit = 'pos.order'

    favor = fields.Char('Favor')
    qurbani = fields.Boolean('Qurbani', default=False)
    # sold offline and not booked when it arrived: to book by hand or refund
    qurbani_to_book = fields.Boolean('Qurbani to Book', copy=False, readonly=True, index='btree_not_null')

    def _order_fields(self, ui_order):
        """To get the value of field in pos session to pos order"""
        res = super(POSOrder, self)._order_fields(ui_order)

        res['favor'] = ui_order.get('favor') or False
        res['qurbani'] = ui_order.get('qurbani') or False

        return res

    def _pos_documents(self, extra_data):
        res = super()._pos_documents(extra_data)
        qurbani_id = (extra_data.get('qurbani') or {}).get('qurbani_id')
        return res + [self.env['qurbani.order'].browse(qurbani_id).exists() if qurbani_id else self.env['qurbani.order']]

    # ------------------------------------------------------------------
    # Qurbani sold offline: booked when the paid order arrives, once
    # ------------------------------------------------------------------

    @api.model
    def _process_order(self, order, draft, existing_order):
        order_id = super()._process_order(order, draft, existing_order)
        booking = ((order.get('data') or {}).get('extra_data') or {}).get('qurbani_booking')
        if booking and not draft:
            pos_order = self.browse(order_id)
            if pos_order.state in ('paid', 'done', 'invoiced'):
                pos_order._qurbani_book_offline(booking)
        return order_id

    def _qurbani_fit_slots(self, lines):
        """Each Qurbani line keeps its slot while it has room; else the next
        free slot of the same animal and day at the same distribution point.
        Returns (lines, moves, missing)."""
        self.ensure_one()
        Demand = self.env['qurbani.slaughter.slot.demand'].sudo()
        Schedule = self.env['distribution.schedule']
        used, moves, missing, fitted = {}, [], [], []
        offered = {}
        for line in lines:
            product = self.env['product.product'].sudo().browse(int(line.get('product_id') or 0)).exists()
            if not product or not _is_qurbani_product(product):
                fitted.append(line)
                continue
            schedule = line.get('qurbani_schedule') or {}
            slot = schedule.get('slot') or {}
            qty = int(line.get('quantity') or 0)
            demand = Demand.browse(int(slot.get('slot_demand_id') or 0)).exists()
            if demand and demand.remaining_hissa - used.get(demand.id, 0) >= qty:
                used[demand.id] = used.get(demand.id, 0) + qty
                fitted.append(line)
                continue
            if product.id not in offered:
                offered[product.id] = Schedule.get_distribution_details(product.id)
            distribution = (slot.get('distribution') or {}).get('location')
            choice = None
            for city, locations in offered[product.id].items():
                for location, slots in locations.items():
                    for raw in slots:
                        if (raw.get('day_id') == slot.get('day_id')
                                and raw.get('distribution_location_id') == distribution
                                and raw.get('slot_demand_id')
                                and raw['remaining_hissa'] - used.get(raw['slot_demand_id'], 0) >= qty):
                            choice = (city, location, raw)
                            break
                    if choice:
                        break
                if choice:
                    break
            label = '%s (%s, %s)' % (product.display_name, schedule.get('name') or '', slot.get('day') or '')
            if not choice:
                missing.append(label)
                continue
            city, location, raw = choice
            used[raw['slot_demand_id']] = used.get(raw['slot_demand_id'], 0) + qty
            new_slot = _pos_slot(raw)
            moves.append(_('%(line)s: slot %(old)s was full, booked in slot %(new)s (slaughter %(start)s-%(end)s)',
                           line=label, old=slot.get('id') or '?', new=new_slot['id'],
                           start=_hours(raw['slaughter_start_time']), end=_hours(raw['slaughter_end_time'])))
            fitted.append(dict(line, qurbani_schedule=dict(schedule, city=city, location=location, slot=new_slot)))
        return fitted, moves, missing

    def _bn_reverse_programs(self, reason):
        """Its cheque cancelled before deposit: the hissa it booked are freed."""
        res = super()._bn_reverse_programs(reason)
        for order in self.sudo():
            bookings = self.env['qurbani.order'].sudo().search([('pos_order_id', '=', order.id)])
            for booking in bookings:
                booking._release_booked_hissa()
                booking.message_post(body=_(
                    'POS order %(order)s that paid this Qurbani was refunded (%(reason)s): its hissa were freed.',
                    order=order.name, reason=reason))
            if order.qurbani_to_book:
                order.qurbani_to_book = False
        return res

    def _qurbani_book_offline(self, booking):
        """The Qurbani sold offline on this paid order: booked once (on its
        reference), in the next free slot if its slot filled up meanwhile;
        if nothing is free the order is kept, marked Qurbani to Book."""
        self.ensure_one()
        Qurbani = self.env['qurbani.order'].sudo()
        ref = booking.get('offline_ref') or False
        done = ref and Qurbani.search([('pos_offline_ref', '=', ref)], limit=1)
        if done:
            done._link_pos(self)
            return done
        try:
            with self.env.cr.savepoint():
                lines, moves, missing = self._qurbani_fit_slots(booking.get('order_lines') or [])
                if missing:
                    return self._qurbani_not_booked(_('no free slot for %s', ', '.join(missing)))
                result = Qurbani.with_context(pos_link_create=True)._create_qurbani_record({
                    'donor_id': self.partner_id.id, 'order_lines': lines})
                if not result or result.get('status') != 'success':
                    return self._qurbani_not_booked((result or {}).get('body') or _('nothing was booked'))
                qurbani = Qurbani.browse(result['id'])
                qurbani.pos_offline_ref = ref
                qurbani._link_pos(self)
                self.sudo().write({'qurbani': True, 'qurbani_to_book': False})
                if moves:
                    body = _('Sold offline on POS order %s, booked when it arrived:', self.pos_reference or self.name)
                    qurbani.message_post(body=Markup('%s<br/>%s') % (body, Markup('<br/>').join(moves)))
                    self._qurbani_note('\n'.join([body] + moves))
                return qurbani
        except Exception as error:  # the paid order must be kept: never stuck on the POS
            _logger.exception('Qurbani of POS order %s not booked', self.name)
            return self._qurbani_not_booked(str(error))

    def _qurbani_note(self, text):
        self.sudo().note = ('%s\n%s' % (self.note or '', text)).strip()

    def _qurbani_not_booked(self, reason):
        _logger.warning('Qurbani of POS order %s not booked: %s', self.name, reason)
        self.sudo().write({'qurbani': True, 'qurbani_to_book': True})
        self._qurbani_note(_('Qurbani not booked (sold offline): %s. Book it by hand or refund.', reason))
        return self.env['qurbani.order']

    def action_qurbani_booked(self):
        """Booked by hand: no longer in Qurbani to Book."""
        if not self.env.user.has_group('point_of_sale.group_pos_manager'):
            raise AccessError(_('Only a Point of Sale Administrator can do this.'))
        self.sudo().write({'qurbani_to_book': False})

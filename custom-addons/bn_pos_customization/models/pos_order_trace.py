import json
import logging
import traceback
from datetime import timedelta

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError
from odoo.modules import module as odoo_module

_logger = logging.getLogger(__name__)

STATES = [
    ('on_device', 'Only on the POS device'),
    ('received', 'Reached the server, not saved'),
    ('failed', 'Failed to save'),
    ('saved', 'Saved'),
    ('deleted', 'Deleted'),
]
# what the POS device tells the server about an order
CLIENT_STAGES = {
    'offline': 'Receipt printed while the server could not be reached',
    'sync_error': 'The server refused the order',
    'waiting': 'Still waiting on the POS device',
}
# after this long without being saved, an order needs someone to look at it
STUCK_AFTER = timedelta(minutes=30)


class PosOrderTrace(models.Model):
    """One record per order the POS ever validated, from the till to the database.

    It is written outside the order's own transaction, so it stays when the order
    does not: an order whose receipt was printed but that never reached the
    database (offline, a server error, a browser whose data was cleared) keeps its
    full data here, and can be sent again from the backend."""
    _name = 'bn.pos.order.trace'
    _description = 'POS Order Tracking'
    _order = 'last_seen desc, id desc'
    _rec_name = 'pos_reference'

    uid = fields.Char('POS Order UID', required=True, index=True, readonly=True)
    pos_reference = fields.Char('Receipt Ref', index=True, readonly=True)
    state = fields.Selection(STATES, default='received', required=True, index=True, readonly=True)
    config_id = fields.Many2one('pos.config', 'Point of Sale', index=True, readonly=True, ondelete='set null')
    session_id = fields.Many2one('pos.session', 'Session', index=True, readonly=True, ondelete='set null')
    cashier_id = fields.Many2one('res.users', 'Cashier', readonly=True, ondelete='set null')
    partner_id = fields.Many2one('res.partner', 'Donor', readonly=True, ondelete='set null')
    amount_total = fields.Float('Amount', readonly=True)
    order_date = fields.Datetime('Order Date', readonly=True)
    order_id = fields.Many2one('pos.order', 'Order', index=True, readonly=True, ondelete='set null')
    pos_order_seq = fields.Char('DN Number', readonly=True)
    printed_offline = fields.Boolean('Receipt printed without DN', readonly=True,
                                     help='The POS printed the receipt before the server saved the order.')
    attempts = fields.Integer('Times sent to the server', readonly=True)
    last_error = fields.Text('Last Error', readonly=True)
    first_seen = fields.Datetime('First Seen', readonly=True, default=fields.Datetime.now)
    last_seen = fields.Datetime('Last Seen', readonly=True, default=fields.Datetime.now)
    deleted_by = fields.Many2one('res.users', 'Deleted By', readonly=True, ondelete='set null')
    deleted_on = fields.Datetime('Deleted On', readonly=True)
    payload = fields.Text('Order Data (as sent by the POS)', readonly=True)
    has_payload = fields.Boolean(compute='_compute_has_payload')
    is_stuck = fields.Boolean('Needs attention', compute='_compute_is_stuck', search='_search_is_stuck')
    event_ids = fields.One2many('bn.pos.order.trace.event', 'trace_id', 'History', readonly=True)

    _sql_constraints = [('uid_unique', 'unique(uid)', 'An order is tracked once.')]

    # ------------------------------------------------------------------ views
    @api.depends('payload')
    def _compute_has_payload(self):
        for trace in self:
            trace.has_payload = bool(trace.payload)

    def _compute_is_stuck(self):
        limit = fields.Datetime.now() - STUCK_AFTER
        for trace in self:
            trace.is_stuck = trace.state in ('on_device', 'received', 'failed') and trace.first_seen < limit

    def _search_is_stuck(self, operator, value):
        domain = [('state', 'in', ('on_device', 'received', 'failed')),
                  ('first_seen', '<', fields.Datetime.now() - STUCK_AFTER)]
        if (operator == '=') != bool(value):
            return ['!'] + ['&'] * (len(domain) - 1) + domain
        return domain

    # ------------------------------------------------------------- recording
    @api.model
    def _order_info(self, data):
        """The fields of a trace read from the order data the POS sends."""
        def _id(model, value):
            return value if isinstance(value, int) and value > 0 and self.env[model].browse(value).exists() else False

        session = _id('pos.session', data.get('pos_session_id'))
        info = {
            'pos_reference': data.get('name') or False,
            'session_id': session,
            'config_id': self.env['pos.session'].browse(session).config_id.id if session else False,
            'cashier_id': _id('res.users', data.get('user_id')),
            'partner_id': _id('res.partner', data.get('partner_id')),
            'amount_total': data.get('amount_total') or 0.0,
        }
        date = data.get('creation_date') or data.get('date_order')
        if date:
            try:
                info['order_date'] = fields.Datetime.to_datetime(str(date).replace('T', ' ')[:19])
            except ValueError:
                pass
        return info

    @api.model
    def _uid_of(self, order):
        data = order.get('data', order)
        return str(data.get('uid') or order.get('id') or data.get('name') or '')

    @api.model
    def _ensure(self, uids, state='received'):
        """The traces of these POS uids, created when missing (safe when two
        requests track the same order at once)."""
        uids = [u for u in dict.fromkeys(uids) if u]
        if uids:
            self.flush_model()
            now = fields.Datetime.now()
            self.env.cr.execute("""
                INSERT INTO bn_pos_order_trace (uid, state, attempts, first_seen, last_seen,
                                                create_uid, create_date, write_uid, write_date)
                SELECT u, %(state)s, 0, %(now)s, %(now)s, %(user)s, %(now)s, %(user)s, %(now)s
                  FROM unnest(%(uids)s::varchar[]) AS u
                ON CONFLICT (uid) DO NOTHING
            """, {'uids': uids, 'now': now, 'user': self.env.uid, 'state': state})
            self.invalidate_model()
        traces = self.search([('uid', 'in', uids)])
        return {t.uid: t for t in traces}

    def _log(self, stage, message=False):
        self.env['bn.pos.order.trace.event'].create([
            {'trace_id': trace.id, 'stage': stage, 'message': message or False} for trace in self])

    @api.model
    def _track(self, orders, stage, error=False):
        """Record what happened to these orders (as the POS sends them)."""
        by_uid = {self._uid_of(order): order for order in orders}
        traces = self._ensure(list(by_uid), 'received' if stage in ('received', 'failed') else 'on_device')
        now = fields.Datetime.now()
        for uid, order in by_uid.items():
            trace = traces.get(uid)
            if not trace:
                continue
            if stage == 'waiting' and trace.state in ('saved', 'deleted'):
                continue
            data = order.get('data', order)
            vals = {key: value for key, value in self._order_info(data).items() if value}
            vals.update(last_seen=now)
            if stage in ('received', 'offline', 'waiting', 'sync_error'):
                vals['payload'] = json.dumps(order, default=str)
            if stage == 'received':
                vals['attempts'] = trace.attempts + 1
                if trace.state != 'saved' or not trace.order_id:
                    vals['state'] = 'received'
            elif stage in ('offline', 'waiting'):
                if stage == 'offline':
                    vals['printed_offline'] = True
            elif stage in ('failed', 'sync_error'):
                if trace.state != 'saved':
                    vals['state'] = 'failed'
                # the server's own error (with where it happened) is kept over the POS's message
                if stage == 'failed' or not trace.last_error:
                    vals['last_error'] = error or False
            trace.write(vals)
            # "still waiting" is noted once, not every minute
            if stage != 'waiting' or trace.event_ids[:1].stage != 'waiting':
                trace._log(stage, error)
        return traces

    @api.model
    def _traces_of(self, orders):
        """{order: trace} - found by receipt reference, created when missing
        (orders made in the backend, or before tracking existed)."""
        found = {t.pos_reference: t for t in self.search([('pos_reference', 'in', orders.mapped('pos_reference'))])}
        # the POS names an order "Order <uid>"
        uid_of = {order: order.pos_reference.split(' ', 1)[-1] if order.pos_reference else 'order-%s' % order.id
                  for order in orders if order.pos_reference not in found}
        created = self._ensure(list(uid_of.values()))
        return {order: found.get(order.pos_reference) or created[uid_of[order]] for order in orders}

    @api.model
    def _dn_of(self, order):
        """The DN # as printed on the receipt (BBSG-C1-2026-0153)."""
        return order.pos_order_seq and order._dn_number() or False

    @api.model
    def _mark_saved(self, order_ids):
        """These orders are in the database: link them to their traces."""
        orders = self.env['pos.order'].browse(order_ids).exists()
        if not orders:
            return
        now = fields.Datetime.now()
        for order, trace in self._traces_of(orders).items():
            if trace.order_id == order and trace.state == 'saved':
                continue
            trace.write({
                'state': 'saved', 'order_id': order.id, 'pos_order_seq': self._dn_of(order),
                'pos_reference': order.pos_reference, 'session_id': order.session_id.id,
                'config_id': order.config_id.id, 'cashier_id': order.user_id.id,
                'partner_id': order.partner_id.id, 'amount_total': order.amount_total,
                'order_date': order.date_order, 'last_error': False, 'last_seen': now,
            })
            trace._log('saved', _('Order %(order)s, DN %(dn)s', order=order.name, dn=self._dn_of(order) or '-'))

    @api.model
    def _after_sync(self, order_ids, uids):
        """After the order's transaction is committed: the orders saved, and
        the ones the server already had (sent twice) found by reference."""
        self._mark_saved(order_ids)
        self._reconcile(uids)

    @api.model
    def _mark_deleted(self, orders):
        """These orders are being deleted: keep who and when, and a copy."""
        if not orders:
            return
        now = fields.Datetime.now()
        for order, trace in self._traces_of(orders).items():
            vals = {
                'state': 'deleted', 'deleted_by': self.env.uid, 'deleted_on': now, 'last_seen': now,
                'pos_reference': order.pos_reference or trace.pos_reference,
                'pos_order_seq': self._dn_of(order) or trace.pos_order_seq,
                'session_id': order.session_id.id, 'config_id': order.config_id.id,
                'cashier_id': order.user_id.id, 'partner_id': order.partner_id.id,
                'amount_total': order.amount_total, 'order_date': order.date_order,
            }
            if not trace.payload:
                vals['payload'] = json.dumps({'deleted_order': {
                    'name': order.name, 'state': order.state, 'lines': [
                        {'product': line.full_product_name or line.product_id.display_name,
                         'qty': line.qty, 'price_subtotal_incl': line.price_subtotal_incl}
                        for line in order.lines],
                    'payments': [{'method': p.payment_method_id.name, 'amount': p.amount}
                                 for p in order.payment_ids]}}, default=str)
            trace.write(vals)
            trace._log('deleted', _('Order %(order)s (%(state)s) deleted by %(user)s',
                                    order=order.name, state=order.state, user=self.env.user.name))

    # ------------------------------------------------ separate transactions
    @api.model
    def _in_own_transaction(self, method, *args, **kwargs):
        """Run a tracking method in its own transaction: it is kept whatever
        happens to the order's, and tracking never breaks a sale."""
        try:
            if odoo_module.current_test and not self.pool.in_test_mode():
                # unit tests never commit: a second connection would not see the
                # test's records (and could wait on them); track in the test's own
                with self.env.cr.savepoint():
                    getattr(self.sudo(), method)(*args, **kwargs)
                return
            with self.pool.cursor() as cr:
                env = api.Environment(cr, self.env.uid or SUPERUSER_ID, {})
                getattr(env[self._name].sudo(), method)(*args, **kwargs)
        except Exception:
            _logger.exception("POS order tracking: could not record %s", method)

    # ----------------------------------------------------------- POS device
    @api.model
    def log_client_events(self, events):
        """Called by the POS: what happened to orders on the device
        (receipt printed offline, refused by the server, still waiting)."""
        if not self.env.user.has_group('point_of_sale.group_pos_user'):
            return False
        Trace = self.sudo()
        events = [e for e in events or [] if isinstance(e, dict) and e.get('stage') in CLIENT_STAGES
                  and isinstance(e.get('order'), dict) and isinstance(e['order'].get('data'), dict)]
        for event in events:
            Trace._track([event['order']], event['stage'],
                         error=event.get('message') or CLIENT_STAGES[event['stage']])
        # orders the device reports that are in fact already saved
        Trace._reconcile([Trace._uid_of(e['order']) for e in events])
        return True

    # -------------------------------------------------------------- checks
    @api.model
    def _reconcile(self, uids=None):
        """Traces not saved whose order is in fact in the database (the POS
        timed out while the server was still saving it): mark them saved."""
        domain = [('state', 'in', ('on_device', 'received', 'failed'))]
        if uids is not None:
            domain.append(('uid', 'in', uids))
        traces = self.search(domain)
        refs = [t.pos_reference for t in traces if t.pos_reference]
        if refs:
            orders = self.env['pos.order'].search([('pos_reference', 'in', refs)])
            self._mark_saved(orders.ids)

    @api.model
    def _cron_check_traces(self):
        self._reconcile()
        # saved traces whose order disappeared without passing through unlink (SQL)
        lost = self.search([('state', '=', 'saved'), ('order_id', '=', False)])
        for trace in lost:
            trace.write({'state': 'deleted'})
            trace._log('deleted', _('The order is no longer in the database (deleted outside Odoo).'))

    # -------------------------------------------------------------- actions
    def action_resend(self):
        """Send the kept order data to the server again, as the POS would."""
        if not self.env.user.has_group('point_of_sale.group_pos_manager'):
            raise UserError(_('Only a Point of Sale Administrator can send an order again.'))
        saved = 0
        for trace in self:
            if trace.state == 'saved' and trace.order_id:
                continue
            try:
                order = json.loads(trace.payload or '{}')
            except ValueError:
                order = {}
            if not isinstance(order, dict) or not isinstance(order.get('data'), dict) or not order['data'].get('name'):
                raise UserError(_('%s has no order data to send.', trace.pos_reference or trace.uid))
            try:
                with self.env.cr.savepoint():
                    result = self.env['pos.order'].with_context(
                        is_receipt_printed=True, bn_resend_to_own_session=True).create_from_ui([order])
            except Exception as error:
                self._in_own_transaction('_track', [order], 'failed', error=str(error))
                raise UserError(_('%(ref)s could not be saved: %(error)s', ref=trace.pos_reference, error=error))
            self._mark_saved([r['id'] for r in result])
            self._reconcile([trace.uid])
            saved += 1
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success', 'title': _('Orders sent'),
                       'message': _('%s order(s) saved.', saved), 'next': {'type': 'ir.actions.act_window_close'}},
        }

    def action_open_order(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'pos.order', 'res_id': self.order_id.id,
                'view_mode': 'form', 'target': 'current'}


class PosOrderTraceEvent(models.Model):
    _name = 'bn.pos.order.trace.event'
    _description = 'POS Order Tracking Event'
    _order = 'id desc'

    trace_id = fields.Many2one('bn.pos.order.trace', required=True, ondelete='cascade', index=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    stage = fields.Selection([
        ('received', 'Reached the server'),
        ('saved', 'Saved'),
        ('failed', 'Server error'),
        ('offline', 'Printed offline'),
        ('sync_error', 'Refused (seen on POS)'),
        ('waiting', 'Waiting on POS'),
        ('deleted', 'Deleted'),
    ], required=True)
    message = fields.Text()
    user_id = fields.Many2one('res.users', 'User', default=lambda self: self.env.uid)


def format_error(error):
    """The error and where it happened, short enough to read."""
    return '%s\n\n%s' % (error, ''.join(traceback.format_exception(error))[-4000:])

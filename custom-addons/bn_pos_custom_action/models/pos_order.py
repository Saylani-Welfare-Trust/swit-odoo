import logging
import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, float_round

_logger = logging.getLogger(__name__)

# the states of a paid order: each has its own receipt number
PAID_STATES = ('paid', 'done', 'invoiced')
# the DN # stored before the order had its number: <branch>-C<counter>-<year>-0000
DN_PLACEHOLDER = re.compile(r'^\S+-C\d+-\d{4}-0000$')


def is_dn_placeholder(value):
    return bool(value) and bool(DN_PLACEHOLDER.match(value))


class _UndoDryRun(Exception):
    """Ends the dry run of an undo (_bn_check_programs_undo): rolled back."""


class POSOrderLine(models.Model):
    _inherit = 'pos.order.line'

    # the extra_data key of the POS Action that added the line (its program)
    bn_program = fields.Char('Program', readonly=True, copy=False)


class POSOrder(models.Model):
    _inherit = 'pos.order'


    source_document = fields.Char('Source Document')
    receive_voucher = fields.Boolean('Receive Voucher', default=False)

    # its own number, never the one of the order it was copied from (refunds)
    pos_order_seq = fields.Char('Custom POS Order Seq', copy=False)
    # program requests this order did not settle, and why (see _bn_program_check / _bn_program_audit)
    bn_program_issue = fields.Text('Program Issue', readonly=True, copy=False)
    # its payment was taken back (refund, cheque cancelled, cheque settled):
    # what it paid on its programs was undone, once
    bn_programs_undone = fields.Boolean('Programs Undone', readonly=True, copy=False)

    def _branch(self):
        """The Branch the order is tagged with: its session's (the shop's)."""
        self.ensure_one()
        return self.session_id.analytic_account_id or self.config_id.analytic_account_id

    def _branch_code(self):
        """Branch code of the DN # and order references: the shop's branch."""
        return self._branch().code or 'UNK'


    def _order_fields(self, ui_order):
        """To get the value of field in pos session to pos order"""
        res = super(POSOrder, self)._order_fields(ui_order)

        res['source_document'] = ui_order.get('source_document') or False
        res['receive_voucher'] = ui_order.get('receive_voucher') or False
        # pos_order_seq is given by the server (_assign_pos_order_seq), never taken from the POS

        return res

    # ------------------------------------------------------------------
    # Receipt number (pos_order_seq), the last part of the DN #
    # <branch code>-C<counter>-<year>-<pos_order_seq>: one sequence per
    # Branch and counter, restarting at 1 every year. Given by the server
    # when the order is saved, so two POS screens (or browsers) of the same
    # counter can never print the same number.
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Process products: the products a program puts on its POS orders
    # (Donation Home Service charges, Microfinance Installment, ...). They
    # are added only by the program's POS Action, which also puts on the
    # order the record it pays (extra_data). A cashier cannot sell them
    # directly: the POS hides them, and the server refuses an order with
    # one of them but without its program's record.
    # ------------------------------------------------------------------
    @api.model
    def _pos_process_products(self):
        """{company setting naming the product: extra_data keys of the POS
        Actions that may add it}. Each program module adds its own."""
        return {}

    @api.model
    def _pos_process_product_map(self, company):
        """{product.product id: (POS Action label, extra_data keys)} of ``company``."""
        company = company.sudo()
        by_name = {}
        for fname, keys in self._pos_process_products().items():
            field = company._fields.get(fname)
            if field and company[fname]:
                by_name.setdefault(company[fname], (field.string, set()))[1].update(keys)
        if not by_name:
            return {}
        products = self.env['product.product'].sudo().with_context(active_test=False).search(
            [('name', 'in', list(by_name))])
        return {product.id: by_name[product.name] for product in products if product.name in by_name}

    @api.model
    def _check_pos_process_products(self, data):
        """Refuse ``data`` (a POS order as the POS sends it) when it sells a
        process product without its program's record. Refund lines of an
        order that had the product pass."""
        session = self.env['pos.session'].sudo().browse(data.get('pos_session_id')).exists()
        process = self._pos_process_product_map(session.company_id or self.env.company)
        if not process:
            return
        extra_data = data.get('extra_data') or {}
        Line = self.env['pos.order.line'].sudo()
        refused = []
        for line in data.get('lines') or []:
            vals = line[2] if isinstance(line, (list, tuple)) and len(line) > 2 else line
            if not isinstance(vals, dict) or vals.get('product_id') not in process:
                continue
            label, keys = process[vals['product_id']]
            refunded = vals.get('refunded_orderline_id') and Line.browse(vals['refunded_orderline_id']).exists()
            if refunded and refunded.product_id.id == vals['product_id']:
                continue
            if any(extra_data.get(key) for key in keys):
                continue
            refused.append(label)
        if refused:
            raise UserError(_(
                '%(products)s cannot be sold directly at the Point of Sale: it is added only through the '
                'Actions button (%(products)s), from its document.',
                products=', '.join(sorted(set(refused)))))

    @api.model
    def _check_pos_refund(self, data):
        """No refund from the POS screen: an order is given back from the
        backend (Return Products), approved by the CFO, then paid."""
        for line in data.get('lines') or []:
            vals = line[2] if isinstance(line, (list, tuple)) and len(line) > 2 else line
            if isinstance(vals, dict) and vals.get('refunded_orderline_id'):
                raise UserError(_(
                    'Refunds are not made at the Point of Sale. Open the order in the backend (Point of Sale > '
                    'Orders) and use "Return Products": the refund is approved by the CFO, then paid.'))

    # ------------------------------------------------------------------
    # Program lines: the order lines a POS Action added for its program
    # record (tagged with the program's extra_data key by the POS). A
    # program record is updated only when the order really carries its
    # lines, for the amount the record expects: a record whose lines the
    # cashier deleted (set aside, another person served on the same
    # order) is never marked paid by someone else's order.
    # ------------------------------------------------------------------
    def _bn_setting_products(self, *settings):
        """The products named in the company ``settings`` (POS Action products)."""
        company = self.company_id.sudo() or self.env.company
        names = [company[name] for name in settings if name in company._fields and company[name]]
        if not names:
            return self.env['product.product']
        return self.env['product.product'].sudo().with_context(active_test=False).search([('name', 'in', names)])

    def _bn_program_lines(self, key, products=None):
        """Lines of the program ``key``. Orders from a POS screen loaded
        before the lines were tagged: the lines of ``products``."""
        self.ensure_one()
        lines = self.sudo().lines  # all of them, whatever the cashier's line rules
        tagged = lines.filtered(lambda line: line.bn_program == key)
        if tagged or products is None or any(lines.mapped('bn_program')):
            return tagged
        return lines.filtered(lambda line: line.product_id in products)

    def _bn_program_check(self, record, key, expected=None, products=None, label=None, lines=None):
        """True when the order carries the lines of program ``key`` (or
        ``lines``, some of them) for a total equal to ``expected`` (any
        non-zero total when ``expected`` is None; 0 only when 0 is expected,
        e.g. the equipment of a 0% deposit request). Otherwise the record is told
        why it was not updated (the order stays: the money moved) and False
        is returned."""
        self.ensure_one()
        if lines is None:
            lines = self._bn_program_lines(key, products)
        paid = sum(lines.mapped('price_subtotal_incl'))
        currency = self.currency_id or self.company_id.currency_id
        reason = None
        if not lines:
            reason = _('the order has no %s line (deleted on the POS before payment)') % (label or key)
        elif currency.is_zero(paid) and (expected is None or not currency.is_zero(expected)):
            reason = _('its %s lines are for 0') % (label or key)
        elif expected is not None and currency.compare_amounts(paid, expected):
            reason = _('its %(label)s lines are for %(paid)s, the record expects %(expected)s') % {
                'label': label or key, 'paid': self._dn_amount(paid), 'expected': self._dn_amount(expected)}
        if not reason:
            return True
        _logger.warning("POS order %s: %s not applied to %s: %s", self.name, key, record.display_name, reason)
        self._bn_program_note(record, reason)
        record = record.sudo()
        if 'pos_order_id' in record._fields:
            # not paid by this order: not linked to it either
            record.filtered(lambda rec: rec.pos_order_id == self).write({'pos_order_id': False, 'pos_reference': False})
        if record and hasattr(record, 'message_post'):
            record.message_post(body=_(
                'POS order %(order)s (%(amount)s) was not applied to this record: %(reason)s. Nothing was '
                'changed here; refund or adjust the order if money was taken for it.',
                order=self.pos_reference or self.name, amount=self._dn_amount(self.amount_total), reason=reason))
        return False

    def _bn_reverse_programs(self, reason):
        """The order's payment was taken back (a refund approved and paid, a
        pending cheque cancelled, a bounced cheque settled): each program
        module undoes what it recorded for the order, or raises UserError
        when it cannot be undone (nothing is then changed). Called through
        _bn_undo_programs, once per order."""
        return True

    def _bn_undo_programs(self, reason):
        """Undo what the orders paid on their programs, once per order."""
        orders = self.sudo().filtered(lambda order: not order.bn_programs_undone)
        if not orders:
            return True
        orders._bn_reverse_programs(reason)
        orders.write({'bn_programs_undone': True})
        return True

    def _bn_check_programs_undo(self, reason):
        """Raise the UserError _bn_undo_programs would raise, changing nothing
        (checked before a refund is approved)."""
        try:
            with self.env.cr.savepoint():
                self._bn_undo_programs(reason)
                self.env.flush_all()
                raise _UndoDryRun()
        except _UndoDryRun:
            pass
        return True

    def _bn_refund_program_orders(self):
        """The orders whose programs the refunds ``self`` undo: those whose
        program lines (the lines a POS Action added) they give back. A refund
        gives back all of them, whole, or none. An order without tagged lines
        (paid before lines were tagged) is undone when it is given back whole."""
        originals = self.env['pos.order']
        for refund in self.sudo():
            refunded = refund.lines.refunded_orderline_id
            for original in refund.refunded_order_ids:
                program_lines = original.lines.filtered('bn_program') or original.lines
                if not (program_lines & refunded):
                    continue
                short = program_lines.filtered(lambda line: line.qty and float_round(
                    -sum(refund.lines.filtered(lambda r: r.refunded_orderline_id == line).mapped('qty')),
                    precision_digits=4) != float_round(line.qty, precision_digits=4))
                if short and original.lines.filtered('bn_program'):
                    raise UserError(_(
                        'Refund %(refund)s gives back part of the program lines of %(order)s (%(lines)s): give '
                        'back all its program lines, with their whole quantity, or none of them.',
                        refund=refund.name, order=original.name,
                        lines=', '.join(line.full_product_name or line.product_id.display_name for line in short)))
                if not short:
                    originals |= original
        return originals

    def _bn_program_note(self, record, reason):
        """Keep on the order the program request it did not settle, and why."""
        self.ensure_one()
        note = '%s: %s' % (record.display_name if record else '-', reason)
        if note not in (self.bn_program_issue or ''):
            self.sudo().bn_program_issue = '\n'.join(filter(None, [self.bn_program_issue, note]))

    # ------------------------------------------------------------------
    # Program Payment Audit: paid orders that settled a request (its number
    # is their Source Document) without carrying a line of its program -
    # orders paid before the lines were checked, where a request set aside
    # on the POS was settled by the next person's order.
    # ------------------------------------------------------------------
    @api.model
    def _bn_program_audit_sources(self):
        """[(program label, model, function(record) -> its products)] of the
        programs whose orders carry the request number as Source Document.
        Each program module adds its own."""
        return []

    @api.model
    def _bn_program_audit(self):
        """Note on every such order the request it settled without its line;
        returns the orders with a program issue."""
        for label, model, products_of in self._bn_program_audit_sources():
            Model = self.env[model].sudo().with_context(active_test=False)
            Model.flush_model(['name'])
            self.flush_model(['source_document', 'state'])
            self.env.cr.execute(SQL(
                """SELECT o.id, r.id FROM pos_order o JOIN %s r ON r.name = o.source_document
                    WHERE o.state IN %s ORDER BY o.id""", SQL.identifier(Model._table), PAID_STATES))
            pairs = self.env.cr.fetchall()
            # one shared prefetch set each: lines, products and request lines read in batches
            orders = self.sudo().browse([order_id for order_id, _rid in pairs])
            records = Model.browse([record_id for _oid, record_id in pairs])
            for order_id, record_id in pairs:
                order = orders.browse(order_id).with_prefetch(orders._prefetch_ids)
                record = records.browse(record_id).with_prefetch(records._prefetch_ids)
                if record.display_name in (order.bn_program_issue or ''):
                    continue  # already noted when the order was paid
                products = products_of(record)
                if not order.lines.filtered(lambda line: line.product_id in products):
                    order._bn_program_note(record, _('settled as Source Document, but the order has no %s line') % label)
        return self.sudo().search([('bn_program_issue', '!=', False)])

    @api.model
    def action_bn_program_audit(self):
        """Program Payment Audit (POS > Reporting): the orders to correct."""
        orders = self._bn_program_audit()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Program Payment Audit'),
            'res_model': 'pos.order',
            'view_mode': 'tree,form',
            'domain': [('id', 'in', orders.ids)],
            'context': {'create': False},
            'help': _('<p class="o_view_nocontent_smiling_face">No order settled a program request without its line.</p>'),
        }

    @api.model
    def _process_order(self, order, draft, existing_order):
        self._check_pos_process_products(order.get('data') or {})
        self._check_pos_refund(order.get('data') or {})
        order_id = super()._process_order(order, draft, existing_order)
        if not draft:
            self.browse(order_id)._assign_pos_order_seq()
        return order_id

    @api.model
    def create_from_ui(self, orders, draft=False):
        """Give the POS the receipt numbers, for the receipt it prints."""
        result = super().create_from_ui(orders, draft=draft)
        seqs = dict(self.sudo().browse([r['id'] for r in result]).mapped(lambda o: (o.id, o.pos_order_seq)))
        for res in result:
            res['pos_order_seq'] = seqs.get(res['id']) or False
        return result

    def action_pos_order_paid(self):
        """Every paid order gets its receipt number, however it is paid: on the
        POS screen, or in the backend (Payment button, a refund approved by the
        CFO, an order saved as draft and paid later). Numbered before it is
        marked paid: what reacts to the payment (livestock records, rider
        collections) then stores the DN # with its number, never with 0000."""
        self.filtered(lambda order: order._is_pos_order_paid())._assign_pos_order_seq()
        result = super().action_pos_order_paid()
        self._assign_pos_order_seq()
        return result

    @api.model_create_multi
    def create(self, vals_list):
        """An order made already paid (imported, made by a program) is numbered too."""
        orders = super().create(vals_list)
        orders.filtered(lambda o: o.state in PAID_STATES and not o.pos_order_seq)._assign_pos_order_seq()
        return orders

    def write(self, vals):
        """However an order becomes paid or posted, it has its receipt number."""
        result = super().write(vals)
        if vals.get('state') in PAID_STATES:
            self.filtered(lambda o: not o.pos_order_seq)._assign_pos_order_seq()
        return result

    @api.model
    def _cron_number_paid_orders(self):
        """Daily: number the paid orders still without one (orders written
        straight into the database, by an import or a script), then put the
        number in the DN # stored with 0000."""
        self._fill_missing_pos_order_seq()
        self._repair_dn_placeholders()

    @api.model
    def _fill_missing_pos_order_seq(self):
        """Number the paid orders left without one (paid in the backend before
        every paid order was numbered), oldest first, and put the number in the
        DN # already stored with -0000 (livestock, rider collections)."""
        orders = self.sudo().search([('state', 'in', PAID_STATES),
                                     ('pos_order_seq', 'in', (False, ''))], order='date_order, id')
        for order in orders:
            order._assign_pos_order_seq()
        return orders

    # where the DN # of an order is copied: (model, field, link to the order)
    _DN_COPIES = (('livestock.slaugther', 'ref', 'pos_order_id'),
                  ('rider.collection', 'dn_number', 'pos_order_id'))

    @api.model
    def _repair_dn_placeholders(self):
        """Orders numbered after their DN # was stored with 0000 (an order saved
        before it was paid): the stored DN # gets the order's number."""
        fields_ = ['source_document'] + (['dn_number'] if 'dn_number' in self._fields else [])
        domain = ['|'] * (len(fields_) - 1) + [(f, '=like', '%-0000') for f in fields_]
        orders = self.sudo().search([('pos_order_seq', 'not in', (False, ''))] + domain)
        # and the orders whose DN # was copied with 0000 (livestock records, rider collections)
        for model, field, link in self._DN_COPIES:
            if model in self.env and {field, link} <= set(self.env[model]._fields):
                orders |= self.env[model].sudo().with_context(active_test=False).search(
                    [(field, '=like', '%-0000'), (link, '!=', False)])[link].filtered('pos_order_seq')
        repaired = self.browse()
        for order in orders.sorted('id'):
            if order._replace_dn_placeholder():
                repaired |= order
        return repaired

    def _replace_dn_placeholder(self):
        """Put the order's number in the DN # stored before it had one
        (<branch>-C<counter>-<year>-0000): on the order (Source Document,
        DN Number) and where it was copied (livestock records, rider
        collection). True when something was replaced."""
        self.ensure_one()
        if not self.pos_order_seq:
            return False
        new_dn = self._dn_number_with(self.pos_order_seq)
        # any DN # ending in 0000, also one made with another branch code,
        # counter or year (the shop's set-up changed since, or the time zone)
        vals = {fname: new_dn for fname in ('source_document', 'dn_number')
                if fname in self._fields and is_dn_placeholder(self[fname])}
        if vals:
            self.sudo().write(vals)
        for model, field, link in self._DN_COPIES:
            if model in self.env and field in self.env[model]._fields:
                Model = self.env[model].sudo().with_context(active_test=False)
                if link not in Model._fields:
                    continue
                # the 0000 DN # is the same for every unnumbered order of the
                # counter: only the records of this order
                records = Model.search([(field, '=like', '%-0000'), (link, '=', self.id)]).filtered(
                    lambda record: is_dn_placeholder(record[field]))
                if records:
                    records.write({field: new_dn})
                    vals[model] = True
        return bool(vals)

    def _export_for_ui(self, order):
        """Orders loaded back in the POS (reprint) keep their receipt number."""
        result = super()._export_for_ui(order)
        result['pos_order_seq'] = order.pos_order_seq or False
        return result

    def _dn_number(self):
        """The DN # printed on every receipt (POS, duplicate, WhatsApp):
        <branch code>-C<counter>-<year>-<receipt number>, the year of the day
        the number was given."""
        self.ensure_one()
        return self._dn_number_with(self.pos_order_seq or '0000')

    def _dn_number_with(self, seq):
        """The DN # of the order with the receipt number ``seq``."""
        self.ensure_one()
        return '%s-C%s-%s-%s' % (self._branch_code(), self.config_id.counter or 0,
                                 self._pos_order_seq_date().year, seq)

    def _dn_datetime(self):
        """Date and time of the order, in the user's time zone (as on the POS receipt)."""
        self.ensure_one()
        return fields.Datetime.context_timestamp(self, self.date_order).strftime('%d-%m-%Y %H:%M') if self.date_order else '--'

    @api.model
    def _dn_amount(self, amount):
        """Amounts of the receipts: whole rupees, rounded as on the POS receipt."""
        return '{:,}'.format(int(float_round(amount or 0.0, precision_digits=0)))

    def _pos_order_seq_date(self):
        """The day of the order in the user's timezone: its year is the DN # year."""
        self.ensure_one()
        return fields.Datetime.context_timestamp(self, self.date_order or fields.Datetime.now()).date()

    def _assign_pos_order_seq(self):
        for order in self.sudo():
            if order.pos_order_seq:
                continue
            seq_date = order._pos_order_seq_date()
            sequence = order._pos_order_sequence(seq_date)
            order.pos_order_seq = sequence.next_by_id(sequence_date=seq_date)
            # a DN # already stored with 0000 (order saved before it was paid)
            order._replace_dn_placeholder()

    def _pos_order_sequence(self, seq_date):
        """The sequence of the order's Branch and counter, with this year's range.

        Locked for the transaction: orders of the same counter are numbered one
        after the other, so a number is never given twice."""
        self.ensure_one()
        branch = self._branch()
        counter = self.config_id.counter or 0
        code = 'bn_pos_order_seq.%s.%s' % (branch.id or 0, counter)
        self.env.cr.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [code])
        Sequence = self.env['ir.sequence'].sudo()
        sequence = Sequence.search([('code', '=', code)], limit=1)
        if not sequence:
            sequence = Sequence.create({
                'name': 'POS Receipt No. %s-C%s' % (branch.code or 'UNK', counter),
                'code': code,
                'implementation': 'no_gap',
                'use_date_range': True,
                'padding': 0,
                'number_increment': 1,
                'company_id': False,
            })
        year_start, year_end = seq_date.replace(month=1, day=1), seq_date.replace(month=12, day=31)
        DateRange = self.env['ir.sequence.date_range'].sudo()
        if not DateRange.search([('sequence_id', '=', sequence.id),
                                 ('date_from', '<=', seq_date), ('date_to', '>=', seq_date)], limit=1):
            # A new year starts at 1; the first year continues after the numbers
            # the POS screens already gave this year (before the server did).
            DateRange.create({
                'sequence_id': sequence.id, 'date_from': year_start, 'date_to': year_end,
                # number_next_actual, not number_next: on create its default (1)
                # would be written over number_next by its inverse
                'number_next_actual': self._last_pos_order_seq(branch, counter, year_start, year_end) + 1,
            })
        return sequence

    def _last_pos_order_seq(self, branch, counter, date_from, date_to):
        """Highest receipt number already used by the Branch and counter in the year."""
        tz = self.env.user.tz or 'UTC'
        self.env.cr.execute("""
            SELECT MAX(o.pos_order_seq::bigint)
              FROM pos_order o
              JOIN pos_session s ON s.id = o.session_id
              JOIN pos_config c ON c.id = s.config_id
             WHERE o.pos_order_seq ~ '^[0-9]{1,15}$'
               AND COALESCE(c.counter, 0) = %s
               AND COALESCE(s.analytic_account_id, c.analytic_account_id, 0) = %s
               AND (o.date_order AT TIME ZONE 'UTC' AT TIME ZONE %s)::date BETWEEN %s AND %s
        """, [counter, branch.id or 0, tz, date_from, date_to])
        return self.env.cr.fetchone()[0] or 0


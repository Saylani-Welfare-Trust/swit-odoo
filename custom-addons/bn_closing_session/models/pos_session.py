from odoo.exceptions import AccessError, UserError
from odoo.tools import float_is_zero, formatLang
from odoo import api, models, fields, _
from collections import defaultdict
import json
import logging

from markupsafe import Markup

_logger = logging.getLogger(__name__)


class PosSession(models.Model):
    _inherit = 'pos.session'

    # Matches (journal item ids) the closing would have reconciled: made when
    # Accounts post the session's entry. Kept, so a reposted entry is matched again.
    closing_reconcile_pending = fields.Text(copy=False, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        # no new session of a counter while one of its closed sessions has its
        # entry in draft (Accounts post it after checking it)
        configs = self.env['pos.config'].browse([vals.get('config_id') for vals in vals_list if vals.get('config_id')])
        configs._check_closing_entries_posted()
        return super().create(vals_list)

    def _after_closing_entry_posted(self):
        """The session's entry was posted: the reconciliations of its closing."""
        Line = self.env['account.move.line'].sudo()
        for session in self.sudo():
            for ids in json.loads(session.closing_reconcile_pending or '[]'):
                lines = Line.browse(ids).exists().filtered(lambda l: not l.reconciled)
                if len(lines) > 1 and all(state == 'posted' for state in lines.mapped('parent_state')) \
                        and len(lines.account_id) == 1:
                    lines.with_company(session.company_id).reconcile()

    # ------------------------------------------------------------
    # CUSTOM FIELDS
    # ------------------------------------------------------------
    restricted_category = fields.Char(related='company_id.restricted_category', readonly=True)
    unrestricted_category = fields.Char(related='company_id.unrestricted_category', readonly=True)

    slip_ids = fields.One2many('pos.session.slip', 'session_id', string='Deposit Slips')
    # its deposit slips can be changed, added and removed (Edit Deposit
    # Slips): closed, its entry a draft
    slips_editable = fields.Boolean(compute='_compute_slips_editable')
    # the methods whose money is deposited by slip (a slip added after the closing)
    slip_method_ids = fields.Many2many('pos.payment.method', compute='_compute_slip_method_ids')

    def _compute_slip_method_ids(self):
        for session in self:
            session.slip_method_ids = session._slip_methods()

    @api.depends('state', 'move_id.state', 'slip_ids')
    def _compute_slips_editable(self):
        for session in self:
            session.slips_editable = session.state == 'closed' and session.move_id.state == 'draft' \
                and bool(session.slip_ids)

    def write(self, vals):
        if 'slip_ids' not in vals:
            return super().write(vals)
        # slips changed together (Edit Deposit Slips): the closing's rules are
        # checked once all of them are written, then the entry follows them
        Slip = self.env['pos.session.slip']
        batch = Slip._new_slip_batch()
        res = super(PosSession, self.with_context(bn_slip_batch=batch)).write(vals)
        Slip._apply_slip_batch(batch)
        return res

    # ------------------------------------------------------------
    # OVERRIDE _get_closed_orders
    # ------------------------------------------------------------
    def _get_closed_orders(self):
        """Every order whose money was taken: like Odoo, minus the refunds still
        waiting for CFO approval or rejected (bn_pos_order).

        All the orders of the session, whoever recorded them, with their
        payments: the closing (its totals, deposit slips and journal entry) is
        the session's. Read as superuser once the user may read the session:
        a cashier allowed to see only some of the payments (e.g. those of their
        own orders) closed an entry with the sales of every order but the
        payments of some only."""
        self.check_access_rule('read')
        return self.sudo().order_ids.filtered(lambda o: o.state not in ('draft', 'cancel', 'cfo_approval', 'reject'))

    # ------------------------------------------------------------
    # DATA COMPUTATION FOR THE CLOSING POPUP
    # ------------------------------------------------------------

    def _compute_closing_details(self):
        """{payment method id: {restricted, unrestricted, neutral}}: what each
        method took, split by the categories of the orders' products. Each
        payment is split and rounded on its own (_payment_split): the parts of
        a method add up to exactly what it took, and to the automatic slip
        lines made from single payments (e.g. one per cheque)."""
        self.ensure_one()
        breakdown = {}
        for payment in self._get_closed_orders().payment_ids:
            amounts = breakdown.setdefault(payment.payment_method_id.id, {'restricted': 0.0, 'unrestricted': 0.0, 'neutral': 0.0})
            for slip_type, amount in self._payment_split(payment).items():
                amounts[slip_type] = self.currency_id.round(amounts[slip_type] + amount)
        return breakdown

    def _order_category_parts(self, order):
        """{restricted, unrestricted, neutral}: the order's amount by category."""
        parts = {'restricted': 0.0, 'unrestricted': 0.0, 'neutral': 0.0}
        for line in order.lines:
            slip_type = {1: 'restricted', 2: 'unrestricted'}.get(self._is_restricted_product(line.product_id), 'neutral')
            parts[slip_type] += line.price_subtotal_incl
        return parts

    def _payment_split(self, payment):
        """{restricted, unrestricted, neutral}: the payment split as its order's
        products, rounded; the rest goes to non-donation so the parts add up to
        the payment (an order totalling 0 has nothing to split by)."""
        currency = self.currency_id
        parts = self._order_category_parts(payment.pos_order_id)
        total = sum(parts.values())
        split = {'restricted': 0.0, 'unrestricted': 0.0}
        if not currency.is_zero(total):
            split = {slip_type: currency.round(payment.amount * parts[slip_type] / total) for slip_type in split}
        split['neutral'] = currency.round(payment.amount - split['restricted'] - split['unrestricted'])
        return split

    def get_auto_slip_lines(self):
        """Closing popup: the deposit slip lines made automatically (none here;
        bn_pos_cheque makes one per cheque). Each: {payment_method_id, type,
        amount, ref, record_id, ...}; their slips are created for the session."""
        self.ensure_one()
        return []

    def _is_restricted_product(self, product):
        if not product.categ_id:
            return 0
        cat_name = (product.categ_id.complete_name or '').lower()
        # an empty setting matches nothing (not every category)
        restricted = (self.company_id.restricted_category or '').strip().lower()
        unrestricted = (self.company_id.unrestricted_category or '').strip().lower()
        if unrestricted and unrestricted in cat_name:
            return 2
        if restricted and restricted in cat_name:
            return 1
        return 0

    def get_closing_control_data(self):
        if not self.env.user.has_group('point_of_sale.group_pos_user'):
            raise AccessError(_("You don't have the access rights to get the point of sale closing control data."))
        self.ensure_one()

        orders = self._get_closed_orders()
        payments = orders.payment_ids.filtered(lambda p: p.payment_method_id.type != "pay_later")
        cash_methods = self.payment_method_ids.filtered(lambda pm: pm.type == 'cash')
        default_cash = cash_methods[0] if cash_methods else None
        total_cash = sum(payments.filtered(lambda p: p.payment_method_id == default_cash).mapped('amount')) if default_cash else 0

        last_session = self.search([('config_id', '=', self.config_id.id), ('id', '<', self.id)], limit=1)
        cash_moves = self.sudo().statement_line_ids.sorted('create_date')
        cash_in_out = [{'name': f'Cash in {i+1}' if move.amount > 0 else f'Cash out {i+1}',
                        'amount': move.amount} for i, move in enumerate(cash_moves)]

        breakdown = self._compute_closing_details()
        slip_methods = self._slip_methods()
        default_cash_details = None
        if default_cash:
            default_cash_details = {
                'name': default_cash.name,
                'amount': (last_session.cash_register_balance_end_real + total_cash +
                           sum(cash_moves.mapped('amount'))),
                'opening': last_session.cash_register_balance_end_real,
                'payment_amount': total_cash,
                'moves': cash_in_out,
                'id': default_cash.id,
                'breakdown': breakdown.get(default_cash.id, {'restricted': 0.0, 'unrestricted': 0.0, 'neutral': 0.0}),
                'skip_amount_input': default_cash.skip_amount_input,
                'use_slips': default_cash in slip_methods,
            }

        other_methods = []
        for pm in self.payment_method_ids - (default_cash if default_cash else self.env['pos.payment.method']):
            pm_payments = orders.payment_ids.filtered(lambda p: p.payment_method_id == pm)
            other_methods.append({
                'name': pm.name,
                'amount': sum(pm_payments.mapped('amount')),
                'number': len(pm_payments),
                'id': pm.id,
                'type': pm.type,
                'breakdown': breakdown.get(pm.id, {'restricted': 0.0, 'unrestricted': 0.0, 'neutral': 0.0}),
                'skip_amount_input': pm.skip_amount_input,
                'use_slips': pm in slip_methods,
            })

        banks = [{'id': bank.id, 'name': bank.name} for bank in self.env['account.journal'].search([('show_in_pos', '=', True)])]

        return {
            'orders_details': {'quantity': len(orders), 'amount': sum(orders.mapped('amount_total'))},
            'opening_notes': self.opening_notes,
            'default_cash_details': default_cash_details,
            'other_payment_methods': other_methods,
            'is_manager': self.user_has_groups("point_of_sale.group_pos_manager"),
            'amount_authorized_diff': self.config_id.amount_authorized_diff if self.config_id.set_maximum_difference else None,
            'bank_list': banks,
        }

    # ------------------------------------------------------------
    # SPLIT ACCOUNTING (deposit slips)
    # ------------------------------------------------------------
    # The money of the "slip" payment methods (cash and bank ones, unless
    # they split their transactions or skip the amount input) is deposited
    # by slip, one per category: restricted / unrestricted / non-donation.
    #   - cash: Odoo's own cash flow is kept (the sales enter the cash
    #     journal and clear the POS receivable); the deposited slips then
    #     leave the cash journal as cash-out lines to the category accounts,
    #     so the drawer keeps only what was counted;
    #   - bank: no combined payment, the session entry debits the category
    #     accounts instead of the POS receivable.
    # The other methods (pay later, split transactions, skip amount input)
    # follow the standard Odoo flow.
    SLIP_TYPES = ('restricted', 'unrestricted', 'neutral')

    def _slip_methods(self):
        # cash is counted (and so deposited by slip) only with cash control
        return self.payment_method_ids.filtered(
            lambda pm: (pm.type == 'bank' or (pm.type == 'cash' and self.config_id.cash_control))
            and not pm.split_transactions and not pm.skip_amount_input)

    def _get_restricted_receivable_account(self, payment_method):
        return (payment_method.restricted_account_id or
                self.company_id.account_default_pos_restricted_receivable_account_id)

    def _get_neutral_receivable_account(self, payment_method):
        return (payment_method.neutral_account_id or
                self.company_id.account_default_pos_neutrnal_receivable_account_id)

    def _get_unrestricted_receivable_account(self, payment_method):
        return (payment_method.unrestricted_account_id or
                self.company_id.account_default_pos_unrestricted_receivable_account_id)

    def _slip_account_label(self, payment_method, slip_type):
        if slip_type == 'restricted':
            return (self._get_restricted_receivable_account(payment_method),
                    self.company_id.restricted_category or _('Restricted'))
        if slip_type == 'unrestricted':
            return (self._get_unrestricted_receivable_account(payment_method),
                    self.company_id.unrestricted_category or _('Unrestricted'))
        return self._get_neutral_receivable_account(payment_method), _('Non Donation')

    def _slip_line_name(self, payment_method, slip_type, ref):
        """Label of a deposit slip item: "<session> - <category> - <method> -
        <slip no>" (Journal Transfer reads the parts back)."""
        label = self._slip_account_label(payment_method, slip_type)[1]
        return ' - '.join(filter(None, [self.name, label, payment_method.name, ref]))

    def _closing_slip_id(self, record_id):
        """The deposit slip a line of the closing screen was saved as (its
        record_id), if it is one of this session's."""
        try:
            slip = self.env['pos.session.slip'].sudo().browse(int(record_id)).exists() if record_id else False
        except (TypeError, ValueError):
            return False
        return slip.id if slip and slip.session_id == self else False

    def _link_closing_slip(self, slip_id, item):
        if slip_id and item:
            self.env['pos.session.slip'].sudo().browse(slip_id).move_line_id = item[:1]

    def _slip_type_label(self, slip_type):
        """The Type a deposit slip of the category is saved with (as the
        closing screen saves it)."""
        company = self.company_id
        return {'restricted': company.restricted_category,
                'unrestricted': company.unrestricted_category}.get(slip_type) or 'Non-Donation'

    def _check_deposit_slip_totals(self, keys):
        """The closing screen's rule, for slips changed, added or removed
        after the closing: the slips of each method and category (``keys``:
        (method, category)) add up to what the session took with the method
        for it, each of its sign. Returns every slip of those categories."""
        self.ensure_one()
        currency = self.currency_id
        fmt = lambda amount: formatLang(self.env, currency.round(amount), currency_obj=currency)
        breakdown = self._compute_closing_details()
        Slip = self.env['pos.session.slip'].sudo()
        session_slips = Slip.search([('session_id', '=', self.id)])
        checked = Slip
        for pm, slip_type in sorted(keys, key=lambda key: (key[0].id, key[1])):
            group = session_slips.filtered(lambda s: s.pos_payment_method_id == pm and s._slip_type_key() == slip_type)
            checked |= group
            expected = breakdown.get(pm.id, {}).get(slip_type, 0.0)
            total = sum(group.mapped('amount'))
            category = self._slip_account_label(pm, slip_type)[1]
            if currency.compare_amounts(total, expected):
                raise UserError(_(
                    'Slips of "%(method)s" (%(category)s Amount) total %(total)s but the expected amount is '
                    '%(expected)s.\nChange the slips of a category together (Edit Deposit Slips on the session), '
                    'so that they still add up.',
                    method=pm.name, category=category, total=fmt(total), expected=fmt(expected)))
            if any(slip.amount * expected <= 0 for slip in group):
                raise UserError(_(
                    'Each slip of "%(method)s" (%(category)s Amount) must be between 0 and %(expected)s.',
                    method=pm.name, category=category, expected=fmt(expected)))
        return checked

    def _parse_slips(self, lines):
        """{payment method: [(type, amount, ref, bank_id, slip_id)]} of the
        slip methods, checked against what each method took. ``slip_id``: the
        deposit slip record of the line (pos.session.slip), if any."""
        rounding = self.currency_id.rounding
        slip_methods = self._slip_methods()
        payments = self._get_closed_orders().payment_ids
        slips = {}
        for pm_id, vals in (lines or {}).items():
            pm = self.env['pos.payment.method'].browse(int(pm_id))
            if pm not in slip_methods:
                continue
            for slip_type in self.SLIP_TYPES:
                for entry in (vals or {}).get(slip_type) or []:
                    amount = entry.get('amount') or 0.0
                    if float_is_zero(amount, precision_rounding=rounding):
                        continue
                    bank = entry.get('bank')
                    slips.setdefault(pm, []).append((
                        slip_type, amount, entry.get('ref') or '',
                        int(bank) if bank and str(bank) != '0' else False,
                        self._closing_slip_id(entry.get('record_id'))))
        for pm in slip_methods:
            expected = sum(payments.filtered(lambda p: p.payment_method_id == pm).mapped('amount'))
            deposited = sum(slip[1] for slip in slips.get(pm, []))
            if not float_is_zero(expected - deposited, precision_rounding=rounding):
                raise UserError(_(
                    "%(method)s: the deposit slips total %(slips)s but the payments total %(expected)s.\n"
                    "Please add a slip for each category.",
                    method=pm.name, slips=self.currency_id.round(deposited),
                    expected=self.currency_id.round(expected)))
            for slip in slips.get(pm, []):
                account, label = self._slip_account_label(pm, slip[0])
                if not account:
                    raise UserError(_("No account defined for %s (%s).", pm.name, label))
        return slips

    def _create_cash_deposits(self, slips):
        """The cash deposited by slip leaves the cash journal."""
        for pm, pm_slips in slips.items():
            if pm.type != 'cash':
                continue
            for slip_type, amount, ref, bank_id, slip_id in pm_slips:
                item = self._create_cash_deposit(pm, slip_type, amount, ref, bank_id)
                self._link_closing_slip(slip_id, item)

    def _create_cash_deposit(self, pm, slip_type, amount, ref, bank_id, date=None):
        """A cash slip: a line of the cash journal taking the cash out of the
        drawer to the category account. Returns the category account's item."""
        account, label = self._slip_account_label(pm, slip_type)
        statement_line = self.env['account.bank.statement.line'].sudo().create({
            'pos_session_id': self.id,
            'journal_id': pm.journal_id.id,
            'amount': -amount,
            'date': date or fields.Date.context_today(self),
            'payment_ref': self._slip_line_name(pm, slip_type, ref),
            'counterpart_account_id': account.id,
        })
        # the slip: the category account debited, and the bank it is deposited to
        item = statement_line.move_id.line_ids.filtered(lambda l: l.account_id == account)
        item.write({
            'bank_journal_id': bank_id,
            'pos_deposit_session_id': self.id,
        })
        return item

    def _create_bank_slip_lines(self, slips):
        """The bank money deposited by slip: debit the category accounts."""
        MoveLine = self.env['account.move.line'].with_context(check_move_validity=False)
        for pm, pm_slips in slips.items():
            if pm.type != 'bank':
                continue
            for slip_type, amount, ref, bank_id, slip_id in pm_slips:
                item = MoveLine.create(self._prepare_bank_slip_line(pm, slip_type, amount, ref, bank_id))
                self._link_closing_slip(slip_id, item)

    def _prepare_bank_slip_line(self, pm, slip_type, amount, ref, bank_id):
        """A bank slip: a line of the session's entry debiting the category account."""
        account, label = self._slip_account_label(pm, slip_type)
        return {
            'move_id': self.move_id.id,
            'name': self._slip_line_name(pm, slip_type, ref),
            'account_id': account.id,
            'debit': amount if amount > 0 else 0.0,
            'credit': -amount if amount < 0 else 0.0,
            'partner_id': False,
            'bank_journal_id': bank_id,
            'pos_deposit_session_id': self.id,
        }

    def _create_bank_payment_moves(self, data):
        """Bank slip methods: no combined receivable line nor payment, the
        slips debit the category accounts instead."""
        if not self.env.context.get('slip_closing'):
            return super()._create_bank_payment_moves(data)
        slip_methods = self._slip_methods()
        combine = data.get('combine_receivables_bank') or {}
        data['combine_receivables_bank'] = {pm: amounts for pm, amounts in combine.items() if pm not in slip_methods}
        data = super()._create_bank_payment_moves(data)
        data['combine_receivables_bank'] = combine
        return data

    def _reconcile_account_move_lines(self, data):
        """Defensively ensure all required keys exist before calling super."""
        if data is None:
            data = {}
        for key in ('payment_method_to_receivable_lines', 'split_cash_statement_lines',
                    'combine_cash_statement_lines', 'split_cash_receivable_lines',
                    'combine_cash_receivable_lines', 'stock_output_lines', 'payment_to_receivable_lines'):
            if data.get(key) is None:
                data[key] = {}
        if isinstance(self.env.context.get('bn_defer_reconcile'), list):
            # the journal items of ``data`` were made with the environment of
            # the closing's entry: given this one, Odoo's matches are deferred
            # and the entry kept in draft (bn_closing_draft_move_ids)
            data = {key: self._with_closing_env(value) for key, value in data.items()}
        return super()._reconcile_account_move_lines(data)

    def _with_closing_env(self, value):
        if isinstance(value, models.BaseModel):
            return value.with_env(self.env)
        if isinstance(value, dict):
            rebound = defaultdict(value.default_factory) if isinstance(value, defaultdict) else {}
            rebound.update((key, self._with_closing_env(item)) for key, item in value.items())
            return rebound
        return value

    # ------------------------------------------------------------
    # CLOSING FLOW OVERRIDES (pass lines correctly)
    # ------------------------------------------------------------
    def _validate_session(self, balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None, lines=None):
        bank_payment_method_diffs = bank_payment_method_diffs or {}
        self.ensure_one()
        data = {}
        sudo = self.user_has_groups('point_of_sale.group_pos_user')

        if self.order_ids.filtered(lambda o: o.state != 'cancel') or self.sudo().statement_line_ids:
            if self.state == 'closed':
                raise UserError(_('This session is already closed.'))
            self._check_if_no_draft_orders()
            self._check_no_pending_refunds()
            self._check_invoices_are_posted()

            slips = self._parse_slips(lines)
            # before the cash difference: the deposited cash is not missing
            self._create_cash_deposits(slips)
            # the bank slip methods have no counted amount of their own
            slip_methods = self._slip_methods()
            bank_payment_method_diffs = {pm_id: diff for pm_id, diff in bank_payment_method_diffs.items()
                                         if pm_id not in slip_methods.ids}

            self.cash_real_transaction = sum(self.sudo().statement_line_ids.mapped('amount'))
            cash_difference_before = self.cash_register_difference

            if self.update_stock_at_closing:
                self._create_picking_at_end_of_session()
                self._get_closed_orders().filtered(lambda o: not o.is_total_cost_computed)._compute_total_cost_at_session_closing(self.picking_ids.move_ids)

            def create_move(session):
                move_data = super(PosSession, session.with_context(slip_closing=True))._create_account_move(
                    balancing_account, amount_to_balance, bank_payment_method_diffs)
                session.with_company(session.company_id)._create_bank_slip_lines(slips)
                return move_data

            try:
                with self.env.cr.savepoint():
                    data = create_move(self.with_company(self.company_id).with_context(
                        check_move_validity=False, skip_invoice_sync=True))
            except AccessError as e:
                if sudo:
                    data = create_move(self.sudo().with_company(self.company_id).with_context(
                        check_move_validity=False, skip_invoice_sync=True))
                else:
                    raise e

            if data is None:
                data = {}

            balance = sum(self.move_id.line_ids.mapped('balance'))
            try:
                with self.move_id._check_balanced({'records': self.move_id.sudo()}):
                    pass
            except UserError:
                details = self._unbalanced_closing_details(balance)
                _logger.warning("POS session %s: closing entry does not balance\n%s", self.name, details)
                self.env.cr.rollback()
                action = self._close_session_action(balance)
                # the closing popup shows these (the action itself is the backend's wizard)
                action['closing_details'] = details
                action['closing_balance'] = balance
                return action

            self.sudo()._post_statement_difference(cash_difference_before, False)

            if self.move_id.line_ids:
                # The entry stays in draft: Accounts check it (analytic
                # distribution ...) and post it. The next session of the
                # counter cannot open until they have.
                for dummy, amount_data in data.get('sales', {}).items():
                    self.env['account.move.line'].browse(amount_data['move_line_id']).sudo().with_company(self.company_id).write({
                        'price_subtotal': abs(amount_data['amount_converted']),
                        'price_total': abs(amount_data['amount_converted']) + abs(amount_data['tax_amount']),
                    })
                self.sudo().order_ids.filtered(lambda o: o.state == 'paid').write({'state': 'done'})
            else:
                self.move_id.sudo().unlink()
            # a draft entry cannot be reconciled: the matches are recorded, and
            # made when the entry is posted (_after_closing_entry_posted)
            # (Odoo posts the entry before matching the cash lines: not this one)
            pending = []
            self.sudo().with_company(self.company_id).with_context(
                bn_defer_reconcile=pending if self.move_id else None,
                bn_closing_draft_move_ids=self.move_id.ids)._reconcile_account_move_lines(data)
            self.sudo().closing_reconcile_pending = json.dumps(pending) if pending else False
        else:
            self.sudo()._post_statement_difference(self.cash_register_difference, False)

        self.write({'state': 'closed'})
        return True

    def _unbalanced_closing_details(self, balance):
        """What the closing entry holds, per account, and what the orders and
        payments add up to: why it does not balance."""
        currency = self.currency_id
        fmt = lambda amount: formatLang(self.env, currency.round(amount), currency_obj=currency)
        orders = self._get_closed_orders()
        payments = orders.payment_ids
        lines = self.move_id.sudo().line_ids
        rows = [_("Difference: %(amount)s (debit %(debit)s, credit %(credit)s).",
                  amount=fmt(balance), debit=fmt(sum(lines.mapped('debit'))), credit=fmt(sum(lines.mapped('credit')))),
                _("Orders: %(orders)s. Payments: %(payments)s.",
                  orders=fmt(sum(orders.mapped('amount_total'))), payments=fmt(sum(payments.mapped('amount'))))]
        mismatched = orders.filtered(
            lambda o: not currency.is_zero(sum(o.payment_ids.mapped('amount')) - o.amount_total))
        if mismatched:
            rows.append(_("Orders whose payments differ from their total: %s.",
                          ', '.join('%s (%s / %s)' % (o.pos_reference or o.name, fmt(o.amount_total),
                                                      fmt(sum(o.payment_ids.mapped('amount')))) for o in mismatched)))
        rows.append(_("Entry lines:"))
        totals = {}
        for line in lines:
            debit, credit = totals.get(line.account_id, (0.0, 0.0))
            totals[line.account_id] = (debit + line.debit, credit + line.credit)
        for account, (debit, credit) in totals.items():
            rows.append('- %s: %s / %s' % (account.display_name, fmt(debit), fmt(credit)))
        return '\n'.join(rows)

    def _check_no_pending_refunds(self):
        """A refund waiting for the CFO has not been decided: closing now would
        leave it out of every session's entry once approved."""
        pending = self.order_ids.filtered(lambda o: o.state == 'cfo_approval')
        if pending:
            raise UserError(_(
                "Refunds waiting for CFO approval: %s. The CFO must approve or reject them before "
                "the session can be closed.", ', '.join(pending.mapped('name'))))

    def action_pos_session_closing_control(self, balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None, lines=None):
        bank_payment_method_diffs = bank_payment_method_diffs or {}
        for session in self:
            if any(order.state == 'draft' for order in session.order_ids):
                raise UserError(_("You cannot close the POS when orders are still in draft"))
            if session.state == 'closed':
                raise UserError(_('This session is already closed.'))
            session.write({'state': 'closing_control', 'stop_at': fields.Datetime.now()})
            if not session.config_id.cash_control:
                return session.action_pos_session_close(balancing_account, amount_to_balance, bank_payment_method_diffs, lines)
            default_cash = session.payment_method_ids.filtered(lambda pm: pm.type == 'cash')[:1]
            if session.rescue and default_cash:
                orders = session._get_closed_orders()
                total_cash = sum(orders.payment_ids.filtered(lambda p: p.payment_method_id == default_cash).mapped('amount')) + session.cash_register_balance_start
                session.cash_register_balance_end_real = total_cash
            return session.action_pos_session_validate(balancing_account, amount_to_balance, bank_payment_method_diffs, lines)

    def action_pos_session_validate(self, balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None, lines=None):
        return self.action_pos_session_close(balancing_account, amount_to_balance, bank_payment_method_diffs, lines)

    def action_pos_session_close(self, balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None, lines=None):
        return self._validate_session(balancing_account, amount_to_balance, bank_payment_method_diffs, lines)

    def close_session_from_ui(self, bank_payment_method_diff_pairs=None, lines=None, cash_counted=None):
        """Closing popup. ``cash_counted``: the cash left in the drawer once
        the slips are deposited (the next session opens with it).

        An entry that does not balance is closed with the difference on the
        company's POS Closing Difference Account, the reason on the entry line
        and the details on the session; without that account nothing is posted
        and the cashier is told why."""
        self.ensure_one()
        slip_method_ids = self._slip_methods().ids
        bank_diffs = {pm_id: diff for pm_id, diff in dict(bank_payment_method_diff_pairs or []).items()
                      if pm_id not in slip_method_ids}
        check = self._cannot_close_session(bank_diffs)
        if check:
            return check
        try:
            cash_counted = float(cash_counted) if cash_counted not in (None, False, '') else (0.0 if cash_counted is not None else None)
        except (TypeError, ValueError):
            return {'successful': False, 'message': _('The counted cash is not a number.'), 'redirect': False}

        def close(session, balancing_account=False, amount_to_balance=0):
            if cash_counted is not None and session.config_id.cash_control and session.cash_journal_id:
                session.cash_register_balance_end_real = cash_counted
            return session.action_pos_session_closing_control(
                balancing_account=balancing_account, amount_to_balance=amount_to_balance,
                bank_payment_method_diffs=bank_diffs, lines=lines)

        difference = False
        try:
            result = close(self)
            account = self.company_id.pos_closing_difference_account_id
            if isinstance(result, dict) and 'successful' not in result and account:
                # nothing was posted (rolled back): close again, the difference on the account
                difference = (result.get('closing_balance', 0.0), result.get('closing_details') or '')
                result = close(self.with_context(closing_difference_remark=_(
                    "Closing difference of %s (see the session)", self.name)), account, difference[0])
        except UserError as e:
            self.env.cr.rollback()
            return {
                'successful': False,
                'message': e.args[0] if e.args else str(e),
                'redirect': False
            }
        if isinstance(result, dict):
            if 'successful' in result:
                return result
            # the entry does not balance and there is no difference account: nothing was posted
            return {
                'successful': False,
                'title': _("The closing entry does not balance"),
                'message': _("Nothing was posted and the session is still open. Set the POS Closing "
                             "Difference Account (Point of Sale settings), or send this to your accountant:\n\n%s",
                             result.get('closing_details') or result.get('name') or ''),
                'redirect': False,
            }
        if difference:
            self.message_post(body=Markup("%s<br/><pre>%s</pre>") % (
                _("Closed with a difference of %(amount)s on %(account)s:",
                  amount=formatLang(self.env, abs(difference[0]), currency_obj=self.currency_id),
                  account=self.company_id.pos_closing_difference_account_id.display_name),
                difference[1]))
        self._message_log(body=_("Point of Sale Session ended"))
        return {"successful": True}

    def _prepare_balancing_line_vals(self, imbalance_amount, move, balancing_account):
        vals = super()._prepare_balancing_line_vals(imbalance_amount, move, balancing_account)
        remark = self.env.context.get('closing_difference_remark')
        if remark:
            vals['name'] = remark
        return vals

    def show_session_slip(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('Deposit Slips'),
            'res_model': 'pos.session.slip',
            'domain': [('session_id', '=', self.id)],
            'view_mode': 'tree,form',
            'target': 'current',
        }

    def action_edit_deposit_slips(self):
        """The slips of the closed session, changed together (amounts moved
        between the slips of a category) while its entry is a draft."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Edit Deposit Slips'),
            'res_model': 'pos.session',
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(self.env.ref('bn_closing_session.pos_session_view_form_deposit_slips').id, 'form')],
            'target': 'new',
        }

    def _loader_params_res_company(self):
        vals = super()._loader_params_res_company()
        vals['search_params']['fields'] += ['restricted_category', 'unrestricted_category']
        return vals

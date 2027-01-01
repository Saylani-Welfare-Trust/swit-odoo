from contextlib import contextmanager

from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools import formatLang


class POSSessionSlip(models.Model):
    _name = 'pos.session.slip'
    _description = "POS Session Slip"

    # what a slip of a closed session keeps from its closing: they decide the
    # account its money is on (the method's account of the category)
    _CLOSING_FIXED_FIELDS = ('session_id', 'pos_payment_method_id', 'type', 'slip_type', 'currency_id')
    # what its journal item, and the Journal Transfer pulled from it, follow
    _DEPOSIT_ITEM_FIELDS = ('bank_id', 'slip_no', 'amount')

    bank_id = fields.Many2one('account.journal', string="Bank")
    session_id = fields.Many2one('pos.session', string="Session")
    session_state = fields.Selection(related='session_id.state', string="Session Status")
    journal_entry_posted = fields.Boolean(compute='_compute_journal_entry_posted')
    pos_payment_method_id = fields.Many2one('pos.payment.method', string="Payment Method")
    currency_id = fields.Many2one('res.currency', 'Currency', default=lambda self: self.env.company.currency_id)

    type = fields.Char('Type')
    # the category of the closing screen (restricted / unrestricted /
    # non-donation): chosen for a slip added after the closing, its Type
    # is then the category's name
    slip_type = fields.Selection(selection='_selection_slip_type', string='Category',
                                 compute='_compute_slip_type', store=True, readonly=False)
    slip_no = fields.Char('Deposit Slip No.')

    # Editable while the session journal entry is still a draft.
    amount = fields.Monetary('Amount', currency_field='currency_id')
    description = fields.Text('Description')

    # the journal item the closing made from the slip: a line of the cash
    # journal (cash) or of the session's entry (bank). Journal Transfer moves
    # it to the bank.
    move_line_id = fields.Many2one('account.move.line', string="Journal Item", readonly=True, copy=False,
                                   index='btree_not_null', ondelete='set null')

    @api.model
    def _selection_slip_type(self):
        company = self.env.company
        return [('restricted', company.restricted_category or _('Restricted')),
                ('unrestricted', company.unrestricted_category or _('Unrestricted')),
                ('neutral', _('Non-Donation'))]

    @api.depends('type')
    def _compute_slip_type(self):
        for slip in self:
            slip.slip_type = slip._type_category()

    @api.depends('session_id.state', 'session_id.move_id.state')
    def _compute_journal_entry_posted(self):
        # a closed session's slips change only while its entry is a draft
        for slip in self:
            session = slip.session_id
            slip.journal_entry_posted = session.state == 'closed' and session.move_id.state in ('posted', 'cancel')

    def write(self, vals):
        fnames = set(vals) - {'move_line_id'}
        if not fnames:
            return super().write(vals)
        self._check_closing_edit(vals)
        to_sync = self.filtered(lambda slip: slip.session_id.state == 'closed') \
            if fnames & set(self._DEPOSIT_ITEM_FIELDS) else self.browse()
        for slip in to_sync:
            # found before the change: a slip closed before slips were linked
            # to their item is matched on its label (its number)
            slip._get_deposit_item()
        res = super().write(vals)
        if to_sync:
            with self._slip_batch() as batch:
                batch['edit'].update(to_sync.ids)
                if 'amount' in vals:
                    batch['amount'].update(to_sync.ids)
        return res

    @api.model
    def _new_slip_batch(self):
        """What changed in the slips of closed sessions: slips changed (and
        those whose amount changed), added and removed."""
        return {'edit': set(), 'amount': set(), 'added': set(), 'removed': []}

    @contextmanager
    def _slip_batch(self):
        """The batch of the slips changed together (Edit Deposit Slips:
        pos.session.write), checked and applied once all of them are
        written; else the change of these slips alone, applied now."""
        batch = self.env.context.get('bn_slip_batch')
        if isinstance(batch, dict):
            yield batch
            return
        batch = self._new_slip_batch()
        yield batch
        self._apply_slip_batch(batch)

    @api.model
    def _apply_slip_batch(self, batch):
        """The closing follows the slips changed, added and removed after it.
        The categories whose amounts changed are checked as the closing screen
        checks them (their slips still add up); the journal items of their
        slips then follow them: made for the slips added, removed with the
        slips removed, given the bank, number and amount of the others."""
        Slip = self.browse()
        edited = Slip.browse(sorted(batch['edit'])).exists()
        added = Slip.browse(sorted(batch['added'])).exists()
        keys = {}
        for slip in Slip.browse(sorted(batch['amount'])).exists() | added:
            keys.setdefault(slip.session_id, set()).add((slip.pos_payment_method_id, slip._slip_type_key()))
        for removed in batch['removed']:
            keys.setdefault(removed['session'], set()).add((removed['pm'], removed['slip_type']))
        to_sync = edited | added
        for session, session_keys in keys.items():
            to_sync |= session._check_deposit_slip_totals(session_keys)
        removed_items = self.env['account.move.line'].sudo()
        for removed in batch['removed']:
            removed_items |= removed['item']
        if to_sync or removed_items:
            to_sync._sync_deposit_items(added=added, removed_items=removed_items)

    def _differs(self, fname, value):
        self.ensure_one()
        current = self[fname]
        if isinstance(current, models.BaseModel):
            current = current.id
        return (current or False) != (value or False)

    def _check_closing_edit(self, vals):
        """The rules of the closing screen, for the slips of a closed session:
        changed only while the session's journal entry is a draft; the method
        and category kept; a bank (of the closing screen) and a number on
        each; no slip of zero."""
        for slip in self.filtered(lambda s: s.session_id.state == 'closed'):
            session = slip.session_id
            name = slip.slip_no or _('(no number)')
            if slip.journal_entry_posted:
                raise UserError(_(
                    "Deposit slip %(slip)s cannot be changed: the journal entry %(entry)s of %(session)s is "
                    "posted. A deposit slip can be changed only while the entry is a draft.",
                    slip=name, entry=session.move_id.display_name, session=session.name))
            for fname in self._CLOSING_FIXED_FIELDS:
                if fname in vals and slip._differs(fname, vals[fname]):
                    raise UserError(_(
                        "The %(field)s of deposit slip %(slip)s cannot be changed once its session is closed.",
                        field=self._fields[fname].string, slip=name))
            if 'bank_id' in vals and slip._differs('bank_id', vals['bank_id']):
                bank = self.env['account.journal'].browse(vals['bank_id'] or [])
                if not bank:
                    raise UserError(_("Deposit slip %s needs the bank it is deposited to.", name))
                if not bank.sudo().show_in_pos:
                    raise UserError(_(
                        "%(bank)s is not a bank of the closing screen (Show in POS): deposit slip %(slip)s "
                        "cannot be deposited to it.", bank=bank.sudo().name, slip=name))
            if 'slip_no' in vals and slip.slip_no and not (vals['slip_no'] or '').strip():
                raise UserError(_("Deposit slip %s needs its Deposit Slip No.", name))
            if 'amount' in vals and slip.currency_id.is_zero(vals['amount'] or 0.0):
                raise UserError(_("The amount of deposit slip %s cannot be zero.", name))

    def _slip_type_key(self):
        """restricted / unrestricted / neutral: the category of the closing
        screen the slip was made under."""
        self.ensure_one()
        return self.slip_type or self._type_category()

    def _type_category(self):
        # its Type is the category's name (as the closing screen saves it)
        self.ensure_one()
        company = self.session_id.company_id or self.env.company
        if self.type and self.type == company.restricted_category:
            return 'restricted'
        if self.type and self.type == company.unrestricted_category:
            return 'unrestricted'
        return 'neutral'

    def _get_deposit_item(self):
        """The journal item the closing made from the slip. A slip closed
        before slips were linked to their item is matched on its label
        ("<session> - <category> - <method> - <slip no>"), its bank and amount."""
        self.ensure_one()
        slip = self.sudo()
        session = slip.session_id
        if slip.move_line_id or session.state != 'closed' or not slip.pos_payment_method_id:
            return slip.move_line_id
        Line = self.env['account.move.line'].sudo()
        items = Line.search([('pos_deposit_session_id', '=', session.id)])
        items -= slip.search([('session_id', '=', session.id), ('move_line_id', 'in', items.ids)]).move_line_id
        label = session._slip_line_name(slip.pos_payment_method_id, slip._slip_type_key(), slip.slip_no)
        items = items.filtered(lambda line: line.name == label)
        exact = items.filtered(lambda line: line.bank_journal_id == slip.bank_id
                               and not line.company_currency_id.compare_amounts(line.balance, slip.amount))
        item = exact[:1] or (items if len(items) == 1 else Line)
        if item:
            slip.move_line_id = item
        return item

    def _sync_deposit_items(self, added=None, removed_items=None):
        """The journal items made from the slips follow them: the bank, the
        slip number (in their label) and the amount. ``added``: slips added
        after the closing, their item is made (a line of the cash journal for
        cash, of the session's entry for a bank); ``removed_items``: the items
        of slips removed, removed with them. Returns the items of the slips."""
        added = added or self.browse()
        Line = self.env['account.move.line'].sudo()
        items = Line
        changes = {}

        def move_changes(move):
            return changes.setdefault(move, {'update': [], 'create': [], 'remove': Line})

        for item in removed_items or Line:
            move_changes(item.move_id)['remove'] |= item
        cash_added = self.browse()
        for slip in self:
            session = slip.session_id
            if slip in added:
                if slip.pos_payment_method_id.type == 'cash':
                    cash_added |= slip
                else:
                    move_changes(session.move_id)['create'].append(slip)
                continue
            item = slip._get_deposit_item()
            if not item:
                if slip.pos_payment_method_id in session._slip_methods() and not slip.currency_id.is_zero(slip.amount):
                    raise UserError(_(
                        "Deposit slip %(slip)s has no journal item of its own in the closing of %(session)s: "
                        "the change cannot be carried to the entry. Correct the entry by hand.",
                        slip=slip.slip_no or _('(no number)'), session=session.name))
                continue
            items |= item
            vals = {}
            if slip.slip_no and not (item.name or '').endswith(' - %s' % slip.slip_no):
                vals['name'] = session._slip_line_name(slip.pos_payment_method_id, slip._slip_type_key(), slip.slip_no)
            if item.bank_journal_id != slip.bank_id:
                vals['bank_journal_id'] = slip.bank_id.id
            if item.company_currency_id.compare_amounts(item.balance, slip.amount):
                vals.update(balance=slip.amount, amount_currency=slip.amount)
            if vals:
                move_changes(item.move_id)['update'].append((item, vals))
        for move, move_vals in changes.items():
            items |= self._write_deposit_items(move, move_vals)
        for slip in cash_added:
            session = slip.session_id
            # on the day of the closing, with the other deposits of the drawer
            date = fields.Date.context_today(slip, session.stop_at) if session.stop_at else None
            item = session.with_company(session.company_id)._create_cash_deposit(
                slip.pos_payment_method_id, slip._slip_type_key(), slip.amount, slip.slip_no, slip.bank_id.id, date)
            slip.sudo().move_line_id = item[:1]
            items |= item
        return items

    @api.model
    def _write_deposit_items(self, move, changes):
        """``changes``: {update: [(item, vals)], create: [slips], remove:
        items} of one entry. Returns the items made.

        A cash slip is a line of the cash journal (posted at closing): the
        cash it takes out of the drawer follows it, and for a new amount it is
        reset to draft and posted again; removed with its slip, it is deleted.
        A bank slip is a line of the session's entry (a draft): the slips of a
        category are changed together, so it still balances."""
        move = move.sudo().with_company(move.company_id).with_context(skip_invoice_sync=True)
        updates, creates, removes = changes['update'], changes['create'], changes['remove']
        made = self.env['account.move.line'].sudo()
        commands = [(1, item.id, vals) for item, vals in updates]
        new_amount = any('balance' in vals for _item, vals in updates)
        if move.statement_line_id:
            if removes:
                # the cash deposit of a slip removed
                move.statement_line_id.unlink()
                return made
            liquidity = move.statement_line_id._seek_for_lines()[0]
            liquidity_vals = {}
            for _item, vals in updates:
                if 'name' in vals:
                    liquidity_vals['name'] = vals['name']
                if 'balance' in vals:
                    liquidity_vals.update(balance=-vals['balance'], amount_currency=-vals['amount_currency'])
            if liquidity_vals:
                commands.append((1, liquidity.id, liquidity_vals))
        else:
            difference = sum(vals['balance'] - item.balance for item, vals in updates if 'balance' in vals) \
                + sum(slip.amount for slip in creates) - sum(removes.mapped('balance'))
            if not move.company_id.currency_id.is_zero(difference):
                raise UserError(_(
                    "The deposit slips no longer add up to their journal items in %(entry)s (a difference of "
                    "%(difference)s): change the slips of a category together, so that they still add up.",
                    entry=move.display_name,
                    difference=formatLang(self.env, difference, currency_obj=move.company_id.currency_id)))
            commands += [(2, item.id) for item in removes]
            if creates:
                MoveLine = self.env['account.move.line'].sudo().with_company(move.company_id).with_context(
                    check_move_validity=False, skip_invoice_sync=True)
                for slip in creates:
                    session = slip.session_id
                    item = MoveLine.create(session._prepare_bank_slip_line(
                        slip.pos_payment_method_id, slip._slip_type_key(), slip.amount, slip.slip_no, slip.bank_id.id))
                    slip.sudo().move_line_id = item
                    made |= item
        repost = new_amount and move.state == 'posted'
        if repost:
            move.button_draft()
        if commands:
            move.write({'line_ids': commands})
        with move._check_balanced({'records': move}):
            pass
        if repost:
            move.action_post()
        return made

    @api.ondelete(at_uninstall=False)
    def _unlink_only_open_session(self):
        # a closed session's slip: removed only while its entry is a draft
        for slip in self.filtered(lambda s: s.session_id.state == 'closed'):
            slip._check_can_remove()

    def _check_can_remove(self):
        self.ensure_one()
        session = self.session_id
        if session.move_id.state != 'draft':
            raise UserError(_(
                "Deposit slip %(slip)s cannot be removed: the journal entry of %(session)s is not a draft. "
                "A deposit slip can be removed only while the entry is a draft.",
                slip=self.slip_no or _('(no number)'), session=session.name))

    def unlink(self):
        # its journal item goes with it (pos.session.slip._apply_slip_batch)
        removed = [{'session': slip.session_id, 'pm': slip.pos_payment_method_id,
                    'slip_type': slip._slip_type_key(), 'item': slip._get_deposit_item()}
                   for slip in self.filtered(lambda s: s.session_id.state == 'closed')]
        res = super().unlink()
        if removed:
            with self._slip_batch() as batch:
                batch['removed'].extend(removed)
        return res

    @api.model_create_multi
    def create(self, vals_list):
        Session = self.env['pos.session']
        for vals in vals_list:
            session = Session.browse(vals.get('session_id'))
            if vals.get('slip_type') and not vals.get('type') and session:
                vals['type'] = session._slip_type_label(vals['slip_type'])
        sessions = Session.browse({v['session_id'] for v in vals_list if v.get('session_id')})
        for session in sessions.filtered(lambda s: s.state == 'closed'):
            if session.move_id.state != 'draft':
                raise UserError(_(
                    "Deposit slips cannot be added to %s: its journal entry is not a draft. A deposit slip can "
                    "be added only while the entry is a draft.", session.name))
        slips = super().create(vals_list)
        added = slips.filtered(lambda s: s.session_id.state == 'closed')
        if added:
            added._check_added_slip()
            with self._slip_batch() as batch:
                batch['added'].update(added.ids)
        return slips

    def _check_added_slip(self):
        """A slip added to a closed session: as on the closing screen, of a
        method whose money is deposited by slip, with its bank (of the
        closing screen), its number and an amount."""
        for slip in self:
            session = slip.session_id
            name = slip.slip_no or _('(no number)')
            pm = slip.pos_payment_method_id
            if pm not in session._slip_methods():
                raise UserError(_(
                    "Deposit slip %(slip)s: the money of %(method)s is not deposited by slip in %(session)s.",
                    slip=name, method=pm.name or _('(no payment method)'), session=session.name))
            if not session._slip_account_label(pm, slip._slip_type_key())[0]:
                raise UserError(_("No account defined for %s (%s).", pm.name,
                                  session._slip_account_label(pm, slip._slip_type_key())[1]))
            if not slip.bank_id:
                raise UserError(_("Deposit slip %s needs the bank it is deposited to.", name))
            if not slip.bank_id.sudo().show_in_pos:
                raise UserError(_(
                    "%(bank)s is not a bank of the closing screen (Show in POS): deposit slip %(slip)s "
                    "cannot be deposited to it.", bank=slip.bank_id.sudo().name, slip=name))
            if not (slip.slip_no or '').strip():
                raise UserError(_("A deposit slip added to %s needs its Deposit Slip No.", session.name))
            if slip.currency_id.is_zero(slip.amount):
                raise UserError(_("The amount of deposit slip %s cannot be zero.", name))


    @api.constrains('slip_no', 'session_id')
    def _check_unique_slip_no(self):
        for slip in self.filtered('slip_no'):
            if self.search_count([
                ('id', '!=', slip.id),
                ('session_id', '=', slip.session_id.id),
                ('slip_no', '=ilike', slip.slip_no.strip()),
            ]):
                raise ValidationError(_(
                    "The Slip No. '%s' is already used in this session. Please use a unique slip number."
                ) % slip.slip_no)

    @api.model
    def create_session_slip(self, session_id, data):
        if not data or not session_id:
            return {
                "status": "error"
            }

        try:
            with self.env.cr.savepoint():
                record = self.create({
                    'bank_id': data['bank_id'],
                    'pos_payment_method_id': data['payment_method_id'],
                    'type': self.env.company.unrestricted_category if data['type'] == 'unrestricted' else self.env.company.restricted_category if data['type'] == 'restricted' else "Non-Donation",
                    'slip_no': data['ref'],
                    'amount': data['amount'],
                    'session_id': session_id
                })
        except (UserError, ValidationError) as e:
            return {"status": "error", "message": str(e.args[0] if e.args else e)}

        return {
            "status": "success",
            "id": record.id
        }
    
    @api.model
    def set_slip_bank(self, record_id, bank_id):
        """Closing popup: the bank chosen on an automatic slip line."""
        slip = self.browse(record_id).exists()
        if not slip:
            return {"status": "error", "message": _("This deposit slip no longer exists.")}
        try:
            with self.env.cr.savepoint():
                slip.bank_id = int(bank_id) if bank_id and str(bank_id) != '0' else False
        except (UserError, ValidationError) as e:
            return {"status": "error", "message": str(e.args[0] if e.args else e)}
        return {"status": "success"}

    @api.model
    def delete_session_slip(self, record_id):
        if not record_id:
            return {
                "status": 'error'
            }
        
        if self.browse(record_id).unlink():
            return {
                "status": 'success'
            }
    
    @api.model
    def delete_session_slips_for_session(self, session_id):
        if not session_id:
            return {
                "status": 'error'
            }
        
        if self.search([('session_id', '=', session_id)]).unlink():
            return {
                "status": 'success'
            }

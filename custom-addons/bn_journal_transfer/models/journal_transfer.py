from odoo import models, fields, api, _
from odoo.exceptions import UserError
import logging

_logger = logging.getLogger(__name__)

status_selection = [       
    ('draft', 'Draft'),
    ('posted', 'Posted'),
    ('cancel', 'Cancelled'),
]


class JournalTransfer(models.Model):
    _name = "journal.transfer"
    _inherit = ['pos.link.mixin', 'mail.thread', 'mail.activity.mixin']
    _description = "Journal Transfer"


    name = fields.Char('Name', default="New")
    descripiton = fields.Char('Description')
    
    session = fields.Char('Session')
    category = fields.Char('Category')
    deposit_slip_no = fields.Char('Deposit Slip No')

    user_id = fields.Many2one('res.users', string="User")
    move_id = fields.Many2one('account.move', string="Account Move")

    date = fields.Date('Transfer Date', index=True)
    accounting_date = fields.Date('Accounting Date')
    
    source_journal_id = fields.Many2one('account.journal', string="Source Journal")
    dest_journal_id = fields.Many2one('account.journal', string="Destination Journal")
    currency_id = fields.Many2one('res.currency', string="Currency", default=lambda self: self.env.company.currency_id)
    remarks = fields.Char('Remarks')
    pos_move_id = fields.Many2one('account.move', string='POS Session Entry')
    # the deposit slip item of the closing it moves to the bank, and its account
    pos_move_line_id = fields.Many2one('account.move.line', string='Deposit Slip Item', readonly=True,
                                       index='btree_not_null', copy=False)
    account_id = fields.Many2one('account.account', string='Transfer From Account', readonly=True,
                                 help='The account of the deposit slip (e.g. the Zakat or Donation account of '
                                      'the POS method), credited when the transfer is posted.')

    # the Branch of the POS shop it was made at; made in the back office: the user's branch
    analytic_account_id = fields.Many2one('account.analytic.account', string="Branch",
                                          compute='_compute_branch', store=True, readonly=True, index='btree_not_null')

    @api.depends('pos_analytic_account_id', 'user_id')
    def _compute_branch(self):
        for rec in self:
            rec.analytic_account_id = rec.pos_analytic_account_id or rec.user_id.employee_id.analytic_account_id
    reference = fields.Char('Reference')
    state = fields.Selection(selection=status_selection, string="Status", default="draft")
    
    amount = fields.Monetary('Amount', currency_field='currency_id')
    

    def init(self):
        # transfers pulled before the link existed: the session of their POS entry
        self.env.cr.execute("""
            UPDATE journal_transfer t SET pos_session_id = s.id
              FROM pos_session s
             WHERE s.move_id = t.pos_move_id AND t.pos_session_id IS NULL
        """)
        super().init()

    def action_transfer(self):
        """Move the deposit slip from its account to the bank: Dr the bank, Cr
        the slip's account (a negative slip, money given back, the other way)."""
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only draft transfers can be posted (%s).') % rec.name)
            # (lines pulled without a bank journal start with the same journal on both sides)
            if not rec.dest_journal_id or rec.source_journal_id == rec.dest_journal_id:
                raise UserError(_('Set the bank the slip was deposited to (Destination Journal) on %s.') % rec.name)
            source_account = rec.account_id or rec.source_journal_id.default_account_id
            bank_account = rec.dest_journal_id.default_account_id
            if not source_account or not bank_account:
                raise UserError(_('%s needs the account of its deposit slip and a default account on the bank journal.') % rec.name)
            currency = rec.currency_id or rec.env.company.currency_id
            if currency.is_zero(rec.amount):
                raise UserError(_('The amount of %s must not be zero.') % rec.name)
            analytic = {str(rec.analytic_account_id.id): 100} if rec.analytic_account_id else False
            amount = abs(rec.amount)
            into_bank = rec.amount > 0
            move_line_vals = [
                {
                    'account_id': bank_account.id,
                    'partner_id': False,
                    'debit': amount if into_bank else 0.0,
                    'credit': 0.0 if into_bank else amount,
                    'name': _('Transfer from %s') % source_account.display_name,
                    'analytic_distribution': analytic,
                },
                {
                    'account_id': source_account.id,
                    'partner_id': False,
                    'debit': 0.0 if into_bank else amount,
                    'credit': amount if into_bank else 0.0,
                    'name': _('Transfer to %s') % rec.dest_journal_id.name,
                    'analytic_distribution': analytic,
                },
            ]

            move_vals = {
                'date': rec.date,
                'journal_id': rec.dest_journal_id.id,
                'line_ids': [(0,0,line) for line in move_line_vals],
                'ref': ' - '.join(filter(None, [_('Transfer'), rec.descripiton or rec.name])),
            }

            move = rec.env['account.move'].with_context(default_source_record_ref='%s,%s' % (rec._name, rec.id)).create(move_vals)
            rec.move_id = move.id
            move.action_post()
            rec._reconcile_slip_item()

            rec.state = 'posted'

    def _reconcile_slip_item(self):
        """Match the transfer with the deposit slip item it moved."""
        self.ensure_one()
        slip_item = self.pos_move_line_id.sudo()
        if not slip_item or not slip_item.account_id.reconcile or slip_item.reconciled \
                or slip_item.parent_state != 'posted':
            return
        item = self.move_id.line_ids.filtered(lambda l: l.account_id == slip_item.account_id and not l.reconciled)
        if item:
            (item + slip_item).reconcile()

    def action_cancel(self):
        for rec in self:
            if rec.state == 'cancel':
                raise UserError(_('Entry is already cancelled'))
            # a posted transfer takes its journal entry with it
            if rec.move_id and rec.move_id.state == 'posted':
                rec.move_id.button_draft()
                rec.move_id.button_cancel()
            rec.state = 'cancel'

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('name') or vals.get('name') == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('journal_transfer') or ('New')
        return super().create(vals_list)
    
    def action_show_entry(self):
        return {
            "name": _("Journal Entry"),
            "type": "ir.actions.act_window",
            "res_model": "account.move",
            "view_mode": "form",
            "res_id": self.move_id.id,
        }
    
    @api.model
    def _pull_pos_entries(self, moves=None):
        """A transfer for each deposit slip of the closed sessions whose entry
        is posted: the cash and bank deposit slips, to move them from their
        account to the bank they were deposited to. Cheques are left out: the
        cheque's Clear moves it to the bank. Called with session entries (from
        Cheque Clear) or by the scheduled action for all of them."""
        self.env.flush_all()
        move_filter = 'AND s.move_id IN %(moves)s' if moves is not None else ''
        if moves is not None and not moves:
            return
        self.env.cr.execute("""
            SELECT l.id
              FROM account_move_line l
              JOIN pos_session s ON s.id = l.pos_deposit_session_id
              JOIN account_move m ON m.id = s.move_id
             WHERE s.state = 'closed' AND m.state = 'posted' AND l.parent_state = 'posted'
               AND l.pos_cheque_id IS NULL AND l.balance != 0 {move_filter}
               AND NOT EXISTS (SELECT 1 FROM journal_transfer t WHERE t.pos_move_line_id = l.id)
               -- a session pulled before the slips were tagged
               AND NOT EXISTS (SELECT 1 FROM journal_transfer t
                                WHERE t.pos_move_id = s.move_id AND t.pos_move_line_id IS NULL)
             UNION
            -- closed before the slips were tagged, never pulled: the bank slip items of the entry
            SELECT l.id
              FROM account_move_line l
              JOIN pos_session s ON s.move_id = l.move_id
             WHERE l.bank_journal_id IS NOT NULL AND l.pos_deposit_session_id IS NULL
               AND l.pos_cheque_id IS NULL AND l.parent_state = 'posted' AND l.balance != 0 {move_filter}
               AND NOT EXISTS (SELECT 1 FROM journal_transfer t WHERE t.pos_move_id = s.move_id)
        """.format(move_filter=move_filter), {'moves': tuple(moves.ids) if moves is not None else None})
        items = self.env['account.move.line'].sudo().browse([row[0] for row in self.env.cr.fetchall()])
        records = []
        for line in items.sorted('id'):
            session = line.pos_deposit_session_id or self.env['pos.session'].sudo().search(
                [('move_id', '=', line.move_id.id)], limit=1)
            vals = self._slip_item_vals(line, session)
            vals.update({
                'pos_move_id': session.move_id.id,
                'pos_move_line_id': line.id,
                'account_id': line.account_id.id,
                'accounting_date': line.date,
                'source_journal_id': line.journal_id.id,
                'date': line.date,
                'user_id': session.user_id.id,
                'pos_session_id': session.id,
            })
            records.append(vals)
        if records:
            self.sudo().create(records)

    @api.model
    def _slip_item_vals(self, line, session=None):
        """What a transfer takes from the deposit slip item it is pulled from,
        and follows when the slip is changed: its label, bank and amount."""
        session = session or line.pos_deposit_session_id
        line_name = line.name or session.name or ''
        parts = [part.strip() for part in line_name.split(' - ')]
        return {
            'descripiton': line_name,
            'session': parts[0] if parts else '',
            'category': parts[1] if len(parts) > 1 else '',
            # "<session> - <category> - <method> - <slip no>"
            'deposit_slip_no': parts[3] if len(parts) > 3 else (parts[2] if len(parts) > 2 else ''),
            'reference': line_name.rsplit(' - ', 1)[-1].strip(),
            'dest_journal_id': line.bank_journal_id.id or False,
            'amount': line.balance,
        }

    def _follow_slip_item(self):
        """The transfers pulled from deposit slip items that were changed (the
        slip was changed while the session's entry was a draft again) take
        the items' label, bank and amount. A posted transfer cannot follow:
        the slip cannot be changed until it is cancelled."""
        for rec in self.filtered(lambda t: t.pos_move_line_id and t.state != 'cancel'):
            vals = {}
            for fname, value in rec._slip_item_vals(rec.pos_move_line_id.sudo()).items():
                current = rec[fname]
                if fname == 'amount':
                    changed = rec.currency_id.compare_amounts(current, value)
                else:
                    changed = (current.id if isinstance(current, models.BaseModel) else current or False) != (value or False)
                if changed:
                    vals[fname] = value
            if not vals:
                continue
            if rec.state == 'posted':
                raise UserError(_(
                    'Deposit slip %(slip)s is already transferred to the bank by %(transfer)s: cancel the '
                    'transfer before changing the slip.', slip=rec.deposit_slip_no or rec.descripiton, transfer=rec.name))
            rec.write(vals)

    @api.model
    def _bn_fix_cheque_and_account(self):
        """Upgrade hook: transfers pulled before the fix. Cheque deposit items of
        closings are tagged with their cheque (matched by session, number and
        bank); the draft transfers of a cheque are cancelled (its Clear moves it
        to the bank); the other draft ones get the account of their slip, which
        they credit instead of the POS journal's account."""
        module = self.env['ir.module.module'].sudo().search([('name', '=', 'bn_journal_transfer')], limit=1)
        if module.state != 'to upgrade':
            return
        Line = self.env['account.move.line'].sudo()
        tagged = 0
        for cheque in self.env['pos.cheque'].sudo().search([('pos_order_id', '!=', False)]):
            move = cheque.pos_order_id.session_id.move_id
            if not move:
                continue
            for line in move.line_ids.filtered(lambda l: l.bank_journal_id and not l.pos_cheque_id
                                               and (l.name or '').endswith(' - %s' % cheque.name)):
                line.pos_cheque_id = cheque
                tagged += 1
        cancelled = filled = 0
        for rec in self.sudo().search([('state', '=', 'draft'), ('pos_move_id', '!=', False)]):
            line = rec.pos_move_line_id or Line.search([
                ('move_id', '=', rec.pos_move_id.id), ('name', '=', rec.descripiton)], limit=1)
            if not line:
                continue
            if line.pos_cheque_id:
                rec.write({'state': 'cancel', 'pos_move_line_id': line.id,
                           'remarks': _('Cheque: moved to the bank by its Clear')})
                cancelled += 1
            elif not rec.account_id:
                rec.write({'pos_move_line_id': line.id, 'account_id': line.account_id.id})
                filled += 1
        _logger.info("journal.transfer upgrade: %s cheque items tagged, %s cheque transfers cancelled, "
                     "%s transfers given their slip account", tagged, cancelled, filled)

    @api.model
    def _split_description(self):
        """Upgrade hook (data/upgrade_hooks.xml): fill session / category /
        deposit slip of the older transfers from their description
        "<session> - <category> - <slip>". Only rows not done yet."""
        self.env.cr.execute("""
            UPDATE journal_transfer
               SET session         = NULLIF(TRIM(SPLIT_PART(descripiton, ' - ', 1)), ''),
                   category        = NULLIF(TRIM(SPLIT_PART(descripiton, ' - ', 2)), ''),
                   deposit_slip_no = NULLIF(TRIM(SPLIT_PART(descripiton, ' - ', 3)), '')
             WHERE descripiton IS NOT NULL AND descripiton <> '' AND session IS NULL
        """)
        if self.env.cr.rowcount:
            _logger.info("journal.transfer: session / category / slip filled on %s transfers", self.env.cr.rowcount)
            self.invalidate_model(['session', 'category', 'deposit_slip_no'])

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from datetime import timedelta
import logging

from markupsafe import Markup

from .bank_reconciliation_master import MATCH_CRITERIA

_logger = logging.getLogger(__name__)

# References of a statement line compared with the Reference of the entries:
# any one of them found there is a reference match
REFERENCE_FIELDS = ('reference', 'reference_1', 'reference_2', 'reference_3', 'reference_4')


class BankReconciliationTransaction(models.Model):
    _name = 'bank.reconciliation.transaction'
    _description = 'Bank Reconciliation Transaction'
    _order = 'date desc, id'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'description'

    master_id = fields.Many2one(
        'bank.reconciliation.master',
        string='Reconciliation Master',
        required=True,
        ondelete='cascade'
    )
    company_id = fields.Many2one(
        'res.company',
        related='master_id.company_id',
        string='Company',
        store=True
    )
    currency_id = fields.Many2one(
        'res.currency',
        related='master_id.currency_id',
        string='Currency'
    )

    date = fields.Date(
        string='Transaction Date',
        required=True
    )
    description = fields.Text(
        string='Description',
        required=True
    )
    
    debit = fields.Monetary(
        string='Debit',
        currency_field='currency_id',
        help='Debit amount for this transaction',
        default=0.0
    )
    credit = fields.Monetary(
        string='Credit',
        currency_field='currency_id',
        help='Credit amount for this transaction',
        default=0.0
    )
    amount = fields.Monetary(
        string='Net Amount',
        compute='_compute_amount',
        store=True,
        currency_field='currency_id',
        help='Net amount (Debit - Credit)'
    )
    
    reference = fields.Char(
        string='Reference Number'
    )
    reference_1 = fields.Char(string='Reference 1')
    reference_2 = fields.Char(string='Reference 2')
    reference_3 = fields.Char(string='Reference 3')
    reference_4 = fields.Char(string='Reference 4')
    payment_reference = fields.Char(
        string='Payment Reference'
    )

    partner_id = fields.Many2one(
        'res.partner',
        string='Partner'
    )
    invoice_number = fields.Char(
        string='Invoice Number'
    )
    account_id = fields.Many2one(
        'account.account',
        string='Account',
        domain="[('deprecated', '=', False)]"
    )

    state = fields.Selection([
        ('draft', 'Draft'),
        ('matched', 'Matched'),
        ('unmatched', 'Unmatched'),
        ('reconciled', 'Reconciled')
    ], string='Status', default='draft', tracking=True)

    confidence_level = fields.Selection([
        ('high', 'High Match'),
        ('medium', 'Medium Match'),
        ('low', 'Low Match')
    ], string='Confidence Level', default='low')

    matched_move_id = fields.Many2one(
        'account.move',
        string='Matched Accounting Entry'
    )
    matched_move_line_id = fields.Many2one(
        'account.move.line',
        string='Matched Journal Item'
    )
    matched_move_line_name = fields.Char(
        string='Matched Line Description',
        compute='_compute_matched_line_info',
        store=False
    )
    matched_move_ref = fields.Char(
        string='Matched Entry Reference',
        compute='_compute_matched_line_info',
        store=False
    )
    
    reconciled = fields.Boolean(
        string='Reconciled',
        default=False
    )
    reconciled_date = fields.Datetime(
        string='Reconciled Date'
    )
    reconciled_by = fields.Many2one(
        'res.users',
        string='Reconciled By'
    )
    
    reconciliation_move_id = fields.Many2one(
        'account.move',
        string='Reconciliation Entry',
        compute='_compute_reconciliation_move_id',
        help='Entry moving this line from the holding account to the Posted Account, '
             'created on Accept and posted by Validate & Complete'
    )

    is_adjustment = fields.Boolean(
        string='Is Adjustment Entry',
        default=False
    )
    adjustment_type = fields.Selection([
        ('bank_charge', 'Bank Charge'),
        ('withholding_tax', 'Withholding Tax'),
        ('interest_income', 'Interest Income'),
        ('miscellaneous', 'Miscellaneous Expense'),
        ('transfer', 'Bank Transfer')
    ], string='Adjustment Type')

    matched_by_amount = fields.Boolean(string='Matched by Amount', default=False)
    matched_by_reference = fields.Boolean(string='Matched by Reference', default=False)
    matched_by_partner = fields.Boolean(string='Matched by Partner', default=False)
    matched_by_invoice = fields.Boolean(string='Matched by Invoice', default=False)
    matched_by_date = fields.Boolean(string='Matched by Date', default=False)
    matched_by_description = fields.Boolean(string='Matched by Description', default=False)
    matched_by_manual = fields.Boolean(string='Matched Manually', default=False)
    match_score = fields.Integer(string='Match Score', default=0)
    match_details = fields.Html(
        string='Why This Match', readonly=True,
        help='What each match option gave when the line was matched, and why it is a High, '
             'Medium or Low Match')

    in_exception = fields.Boolean(string='In Exception Queue', default=False)
    exception_reason = fields.Text(string='Exception Reason')
    follow_up_needed = fields.Boolean(string='Follow-up Needed', default=False)
    follow_up_notes = fields.Text(string='Follow-up Notes')

    created_by = fields.Many2one(
        'res.users',
        string='Created By',
        default=lambda self: self.env.user,
        readonly=True
    )
    write_date = fields.Datetime(
        string='Last Modified',
        readonly=True
    )
    previous_account_id = fields.Many2one(
        'account.account',
        string='Previous Account'
    )

    _sql_constraints = [
        ('unique_master_transaction', 'unique(master_id, reference, date, debit, credit)',
         'A transaction with this reference, date, and amount already exists in this reconciliation batch.')
    ]

    @api.constrains('debit', 'credit')
    def _check_amounts(self):
        for record in self:
            if record.debit < 0 or record.credit < 0:
                raise ValidationError(_('Debit and Credit amounts cannot be negative.'))
            if record.debit == 0 and record.credit == 0:
                raise ValidationError(_('Debit and Credit cannot both be zero.'))

    @api.depends('debit', 'credit')
    def _compute_amount(self):
        for record in self:
            # money in (Credit on the statement) positive, as the Closing Balance
            record.amount = (record.credit or 0.0) - (record.debit or 0.0)

    @api.depends('matched_move_line_id')
    def _compute_matched_line_info(self):
        for record in self:
            if record.matched_move_line_id:
                record.matched_move_line_name = record.matched_move_line_id.name or ''
                record.matched_move_ref = record.matched_move_line_id.move_id.ref or ''
            else:
                record.matched_move_line_name = False
                record.matched_move_ref = False

    @api.depends('state', 'master_id.move_id', 'master_id.posted_account_id', 'matched_move_line_id.account_id')
    def _compute_reconciliation_move_id(self):
        reconciled = self.env['bank.reconciliation.reconciled'].search([
            ('transaction_id', 'in', [id_ for id_ in self.ids if isinstance(id_, int)]),
        ])
        moves = {record.transaction_id.id: record.reconciliation_move_id for record in reconciled}
        for record in self:
            move = moves.get(record.id) if record.state == 'reconciled' else False
            master = record.master_id
            # Reconciliations validated before the entries were made per line have
            # one entry for all their lines, except those booked on the Posted Account
            if (not move and record.state == 'reconciled' and master.move_id
                    and record.matched_move_line_id.account_id != master.posted_account_id):
                move = master.move_id
            record.reconciliation_move_id = move or False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if 'amount' in vals and 'debit' not in vals and 'credit' not in vals:
                if vals['amount'] >= 0:
                    vals['credit'] = vals['amount']
                    vals['debit'] = 0.0
                else:
                    vals['credit'] = 0.0
                    vals['debit'] = abs(vals['amount'])
            if not vals.get('state'):
                vals['state'] = 'draft'
        return super().create(vals_list)

    def write(self, vals):
        if 'amount' in vals and 'debit' not in vals and 'credit' not in vals:
            if vals['amount'] >= 0:
                vals['credit'] = vals['amount']
                vals['debit'] = 0.0
            else:
                vals['credit'] = 0.0
                vals['debit'] = abs(vals['amount'])
        if 'account_id' in vals and self.account_id:
            self.previous_account_id = self.account_id.id
        return super(BankReconciliationTransaction, self).write(vals)

    def _auto_match_transactions(self):
        # already reconciled: one query instead of one per transaction
        done_ids = set(self.env['bank.reconciliation.reconciled'].search(
            [('transaction_id', 'in', self.ids)]).transaction_id.ids)
        for transaction in self:
            # Skip if already reconciled
            if transaction.state == 'reconciled' or transaction.id in done_ids:
                continue
            if transaction.state not in ['draft', 'unmatched']:
                continue
            
            candidates = transaction._search_candidate_move_lines()
            matches = transaction._find_matching_move_lines(candidates)
            best_match = transaction._select_best_match(matches)
            if best_match:
                same_score = sum(1 for m in matches if m['score'] == best_match['score']) - 1
                transaction._apply_match(
                    dict(best_match, compared=len(candidates), same_score=same_score), manual=False)
            else:
                transaction.write({
                    'state': 'unmatched',
                    'confidence_level': 'low',
                    'match_score': 0,
                    'match_details': transaction._no_match_details(len(candidates)),
                })

    def _get_date_window(self):
        """Dates of the journal items compared with the line: the same day on the
        first pass of the matching, then within the date tolerance"""
        self.ensure_one()
        if not self.date:
            return False, False
        days = 0 if self.env.context.get('bank_rec_same_day') else self.master_id.match_tolerance_days or 3
        return self.date - timedelta(days=days), self.date + timedelta(days=days)

    def _search_candidate_move_lines(self):
        """Journal items of the selected journal compared with the line - EXCLUDING already reconciled ones"""
        self.ensure_one()
        # Only the selected journal's entries are compared with the statement
        domain = self.master_id._get_candidate_move_line_domain(self)
        if self.master_id.match_by_amount:
            # Searching on the amount keeps every candidate: a busy journal has more
            # items in the date window than the search limit
            tolerance = self.master_id.match_tolerance_amount or 0.01
            balance = abs(self.amount) if self.credit > self.debit else -abs(self.amount)
            domain += [('balance', '>=', balance - tolerance), ('balance', '<=', balance + tolerance)]

        from_date, to_date = self._get_date_window()
        if from_date:
            domain.append(('date', '>=', from_date))
            domain.append(('date', '<=', to_date))

        move_lines = self.env['account.move.line'].search(domain, limit=1000)
        # Double check that the move line is not reconciled
        return move_lines.filtered(lambda line: not line.reconciled)

    def _find_matching_move_lines(self, move_lines=None):
        """Journal items scoring above 0 for this line, best first"""
        self.ensure_one()
        if move_lines is None:
            move_lines = self._search_candidate_move_lines()
        matches = []
        for move_line in move_lines:
            if self.master_id.match_by_amount and not self._check_amount_match(move_line):
                continue
            
            result = self._score_move_line(move_line)
            if result['score'] > 0:
                matches.append({
                    'move_line': move_line,
                    'move': move_line.move_id,
                    'score': result['score'],
                    'criteria': result['criteria'],
                    'rows': result['rows'],
                    'balance': move_line.balance,
                    'debit': move_line.debit,
                    'credit': move_line.credit,
                    'date': move_line.date,
                    'move_line_display': move_line.display_name or move_line.name,
                    'move_ref': move_line.move_id.ref or '',
                })
        # On the same score the entry closest to the statement date comes first,
        # so that same-amount donations are not matched with another day's entry
        return sorted(matches, key=lambda x: (
            -x['score'],
            abs((x['date'] - self.date).days) if self.date and x['date'] else 0,
        ))

    def _score_move_line(self, move_line):
        """Score of a journal item for this line by the reconciliation's ticks and
        points, with what each option gave and why"""
        self.ensure_one()
        master = self.master_id
        score, criteria, rows = 0, {}, []
        for key, tick, points_field, label in MATCH_CRITERIA:
            matched, reason = getattr(self, '_explain_%s_match' % key)(move_line)
            ticked, points = master[tick], master[points_field]
            earned = points if ticked and matched else 0
            if ticked and matched:
                score += earned
                criteria[key] = True
            rows.append({
                'key': key, 'label': label, 'ticked': ticked, 'matched': matched,
                'points': points, 'earned': earned, 'reason': reason,
            })
        return {'score': score, 'criteria': criteria, 'rows': rows}

    @staticmethod
    def _format_amount(amount):
        return '{:,.2f}'.format(amount or 0.0)

    def _explain_amount_match(self, move_line):
        tolerance = self.master_id.match_tolerance_amount or 0.01
        return self._check_amount_match(move_line), _(
            'Statement %(line)s, journal item %(item)s (tolerance %(tolerance)s)',
            line=self._format_amount(abs(self.amount)), item=self._format_amount(abs(move_line.balance)),
            tolerance=tolerance)

    def _explain_reference_match(self, move_line):
        references = self._get_references()
        move_ref = move_line.move_id.ref or ''
        if not references:
            return False, _('The statement line has no reference')
        if not move_ref:
            return False, _('The entry has no Reference')
        found = [ref for ref in references if ref.lower() in move_ref.lower()]
        if found:
            return self._check_reference_match(move_line), _(
                '%(found)s found in the entry Reference "%(ref)s"', found=', '.join(found), ref=move_ref)
        return self._check_reference_match(move_line), _(
            'None of %(refs)s is in the entry Reference "%(ref)s"', refs=', '.join(references), ref=move_ref)

    def _explain_partner_match(self, move_line):
        if not self.partner_id:
            return False, _('The statement line has no partner')
        if not move_line.partner_id:
            return False, _('The journal item has no partner')
        return self._check_partner_match(move_line), _(
            'Statement %(line)s, journal item %(item)s',
            line=self.partner_id.display_name, item=move_line.partner_id.display_name)

    def _explain_invoice_match(self, move_line):
        if not self.invoice_number:
            return False, _('The statement line has no invoice number')
        matched = self._check_invoice_match(move_line)
        return matched, _(
            '"%(number)s" %(result)s the entry number "%(name)s" or its origin "%(origin)s"',
            number=self.invoice_number, result=_('found in') if matched else _('is not in'),
            name=move_line.move_id.name or '', origin=move_line.move_id.invoice_origin or '')

    def _explain_payment_match(self, move_line):
        if not self.payment_reference:
            return False, _('The statement line has no payment reference')
        payment_ref = move_line.move_id.payment_reference or ''
        if not payment_ref:
            return False, _('The entry has no payment reference')
        matched = self._check_payment_match(move_line)
        return matched, _(
            '"%(line)s" %(result)s the entry payment reference "%(entry)s"',
            line=self.payment_reference, result=_('found in') if matched else _('is not in'), entry=payment_ref)

    def _explain_date_match(self, move_line):
        if not self.date or not move_line.date:
            return False, _('No date to compare')
        return self._check_date_match(move_line), _(
            'Statement %(line)s, journal item %(item)s: %(days)s day(s) apart (tolerance %(tolerance)s)',
            line=self.date, item=move_line.date, days=abs((self.date - move_line.date).days),
            tolerance=self.master_id.match_tolerance_days or 3)

    def _explain_description_match(self, move_line):
        if not self.description:
            return False, _('The statement line has no description')
        if not move_line.name:
            return False, _('The journal item has no label')
        keywords = self.description.lower().split()
        found = sum(1 for keyword in keywords if keyword in move_line.name.lower())
        return self._check_description_match(move_line), _(
            '%(found)s of %(words)s words found in the journal item label "%(label)s" (half needed)',
            found=found, words=len(keywords), label=move_line.name)

    def _match_details_html(self, rows, summary):
        """Table of what each match option gave, under a summary"""
        def result(row):
            if not row['ticked']:
                return _('Not ticked (would match)') if row['matched'] else _('Not ticked')
            return _('Matched') if row['matched'] else _('Not matched')

        def points(row):
            if not row['ticked']:
                return '-'
            return '+%s' % row['earned'] if row['matched'] else '0 / %s' % row['points']

        body = Markup().join(
            Markup('<tr class="%s"><td>%s</td><td>%s</td><td>%s</td><td class="text-end">%s</td><td>%s</td></tr>') % (
                'table-success' if row['earned'] else ('text-muted' if not row['ticked'] else ''),
                row['label'], _('Yes') if row['ticked'] else _('No'), result(row), points(row), row['reason'])
            for row in rows
        )
        return Markup(
            '<p>%s</p><table class="table table-sm table-bordered"><thead><tr>'
            '<th>%s</th><th>%s</th><th>%s</th><th class="text-end">%s</th><th>%s</th>'
            '</tr></thead><tbody>%s</tbody></table>'
        ) % (summary, _('Option'), _('Ticked'), _('Result'), _('Points'), _('Why'), body)

    def _score_summary(self, score):
        master = self.master_id
        level = dict(self._fields['confidence_level'].selection)[master._get_confidence_level(score)]
        return _(
            'Score %(score)s: %(level)s. High Match from %(high)s, Medium Match from %(medium)s; '
            'the best possible score with the ticked options is %(best)s.',
            score=score, level=level, high=master.high_match_score, medium=master.medium_match_score,
            best=master.max_match_score)

    def _no_match_details(self, compared):
        """Why no journal item was matched with the line"""
        self.ensure_one()
        master = self.master_id
        date_from, date_to = self._get_date_window()
        if compared:
            reason = _(
                '%(count)s journal item(s) of %(journal)s dated %(from)s to %(to)s were compared, '
                'but none matched a ticked option.',
                count=compared, journal=master.journal_id.display_name, **{'from': date_from, 'to': date_to})
        else:
            amount = _(' of %(amount)s (tolerance %(tolerance)s)',
                       amount=self._format_amount(abs(self.amount)),
                       tolerance=master.match_tolerance_amount or 0.01) if master.match_by_amount else ''
            reason = _(
                'Nothing to compare: %(journal)s has no posted %(direction)s item%(amount)s dated %(from)s to '
                '%(to)s that is not reconciled yet or held by another statement line. Items on income, '
                'expense, receivable and payable accounts are never compared.',
                journal=master.journal_id.display_name,
                direction=_('money in') if self.credit > self.debit else _('money out'),
                amount=amount, **{'from': date_from, 'to': date_to})
        return Markup('<p>%s</p>') % reason

    def _check_amount_match(self, move_line):
        # The side is already checked by the candidate domain: money in on the
        # statement (Credit) is a debit on the bank side, money out a credit
        tolerance = self.master_id.match_tolerance_amount or 0.01
        return abs(abs(move_line.balance) - abs(self.amount)) <= tolerance

    def _get_references(self):
        """The filled references of the line: Reference Number and Reference 1 to 4"""
        self.ensure_one()
        references = (self[name] for name in REFERENCE_FIELDS)
        return [ref.strip() for ref in references if ref and ref.strip()]

    def _check_reference_match(self, move_line):
        # Any one of the line's references found in the entry's Reference
        # (case ignored) is a match
        move_ref = (move_line.move_id.ref or '').lower()
        if not move_ref:
            return False
        return any(ref.lower() in move_ref for ref in self._get_references())

    def _check_partner_match(self, move_line):
        if not self.partner_id:
            return False
        if move_line.partner_id and move_line.partner_id.id == self.partner_id.id:
            return True
        return False

    def _check_invoice_match(self, move_line):
        if not self.invoice_number:
            return False
        invoice_origin = move_line.move_id.invoice_origin or ''
        move_name = move_line.move_id.name or ''
        if self.invoice_number in invoice_origin or self.invoice_number in move_name:
            return True
        return False

    def _check_payment_match(self, move_line):
        if not self.payment_reference:
            return False
        payment_ref = move_line.move_id.payment_reference or ''
        if self.payment_reference in payment_ref:
            return True
        return False

    def _check_date_match(self, move_line):
        if not self.date or not move_line.date:
            return False
        days = self.master_id.match_tolerance_days or 3
        date_diff = abs((self.date - move_line.date).days)
        if date_diff <= days:
            return True
        return False

    def _check_description_match(self, move_line):
        if not self.description or not move_line.name:
            return False
        keywords = self.description.lower().split()
        move_text = move_line.name.lower()
        match_count = sum(1 for keyword in keywords if keyword in move_text)
        if match_count >= len(keywords) * 0.5:
            return True
        return False

    def _select_best_match(self, matches):
        if not matches:
            return None
        best_match = matches[0]
        high_score_matches = [m for m in matches if m['score'] == best_match['score']]
        if len(high_score_matches) > 1:
            exact_amount = [m for m in high_score_matches if m['criteria'].get('amount')]
            if exact_amount:
                return exact_amount[0]
            partner_match = [m for m in high_score_matches if m['criteria'].get('partner')]
            if partner_match:
                return partner_match[0]
        return best_match

    def _apply_match(self, match, manual=True):
        """Apply the match to this transaction"""
        if not match:
            return
        
        # Prevent re-reconciliation
        if self.state == 'reconciled':
            return
        
        if self.env['bank.reconciliation.reconciled'].search_count([('transaction_id', '=', self.id)]) > 0:
            return
        
        if manual:
            move_line = match.get('move_line') if isinstance(match, dict) else False
            details = False
            if move_line:
                result = self._score_move_line(move_line)
                details = self._match_details_html(result['rows'], _(
                    'Matched by hand: always a High Match (score 100). By the match options the '
                    'chosen journal item would score %(score)s.', score=result['score']))
            self.write({
                'match_details': details,
                'state': 'matched',
                'matched_move_id': match['move'].id if isinstance(match, dict) and match.get('move') else False,
                'matched_move_line_id': match['move_line'].id if isinstance(match, dict) and match.get('move_line') else False,
                'matched_by_manual': True,
                'confidence_level': 'high',
                'match_score': 100,
                'matched_by_amount': True,
                'matched_by_reference': False,
                'matched_by_partner': False,
                'matched_by_invoice': False,
                'matched_by_date': False,
                'matched_by_description': False,
            })
        else:
            self.write({
                'state': 'matched',
                'matched_move_id': match['move'].id,
                'matched_move_line_id': match['move_line'].id,
                'matched_by_amount': match['criteria'].get('amount', False),
                'matched_by_reference': match['criteria'].get('reference', False),
                'matched_by_partner': match['criteria'].get('partner', False),
                'matched_by_invoice': match['criteria'].get('invoice', False),
                'matched_by_date': match['criteria'].get('date', False),
                'matched_by_description': match['criteria'].get('description', False),
                'matched_by_manual': False,
                'match_score': match['score'],
                'confidence_level': self.master_id._get_confidence_level(match['score']),
            })
            summary = self._score_summary(match['score'])
            if match.get('compared'):
                summary += ' ' + _('%(count)s journal item(s) compared; this one had the best score.',
                                   count=match['compared'])
            if match.get('same_score'):
                summary += ' ' + _('%(count)s other item(s) had the same score: an amount or partner '
                                   'match comes first, then the one closest to the statement date.',
                                   count=match['same_score'])
            rows = match.get('rows') or self._score_move_line(match['move_line'])['rows']
            self.match_details = self._match_details_html(rows, summary)

        # The account comes from the journal item the statement line is matched to
        if self.matched_move_line_id:
            self.account_id = self.matched_move_line_id.account_id

    def _mark_move_lines_reconciled(self, lines):
        """Flag the whole entries of these journal items, so that no other
        statement line is matched with another item of the same entry"""
        self.ensure_one()
        lines.mapped('move_id.line_ids').write({
            'is_bank_reconciled': True,
            'bank_reconciliation_id': self.master_id.id,
            'bank_reconciliation_date': fields.Date.today(),
            'bank_reconciliation_transaction_id': self.id,
        })

    def _release_move_lines(self):
        """Make the journal items reconciled by these statement lines available again"""
        lines = self.env['account.move.line'].search([
            ('bank_reconciliation_transaction_id', 'in', self.ids)
        ])
        lines.write({
            'is_bank_reconciled': False,
            'bank_reconciliation_id': False,
            'bank_reconciliation_date': False,
            'bank_reconciliation_transaction_id': False,
        })
        return lines

    def action_manual_match(self):
        self.ensure_one()
        if self.state == 'reconciled':
            raise UserError(_('This transaction is already reconciled.'))
        if self.env['bank.reconciliation.reconciled'].search_count([('transaction_id', '=', self.id)]) > 0:
            raise UserError(_('This transaction already has a reconciled record. Cannot reconcile again.'))
        
        return {
            'name': _('Manual Match'),
            'type': 'ir.actions.act_window',
            'res_model': 'reconcile.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_master_id': self.master_id.id,
                'default_transaction_id': self.id,
                'default_create_journal_entry': True,
                # Intelligent Match shows the items scoring a Medium Match or more
                'default_match_threshold': self.master_id.medium_match_score,
            }
        }

    def action_accept_match(self):
        self.ensure_one()
        if self.state == 'reconciled':
            raise UserError(_('This transaction is already reconciled.'))
        if self.state != 'matched':
            raise UserError(_('Only matched transactions can be accepted.'))
        if not self.account_id:
            raise UserError(_('Please select an account for this transaction.'))
        
        existing_reconciled = self.env['bank.reconciliation.reconciled'].search([
            ('transaction_id', '=', self.id)
        ], limit=1)
        if existing_reconciled:
            raise UserError(_('This transaction already has a reconciled record. Cannot reconcile again.'))
        
        self._create_reconciled_record()
        
        self.write({
            'state': 'reconciled',
            'reconciled': True,
            'reconciled_date': fields.Datetime.now(),
            'reconciled_by': self.env.user.id,
        })
        
        return True

    def action_accept_and_create_journal(self):
        self.ensure_one()
        if self.state == 'reconciled':
            raise UserError(_('This transaction is already reconciled.'))
        if self.state != 'matched':
            raise UserError(_('Only matched transactions can be accepted.'))
        if not self.account_id:
            raise UserError(_('Please select an account for this transaction.'))
        
        existing_reconciled = self.env['bank.reconciliation.reconciled'].search([
            ('transaction_id', '=', self.id)
        ], limit=1)
        if existing_reconciled:
            raise UserError(_('This transaction already has a reconciled record. Cannot reconcile again.'))
        
        reconciled = self._create_reconciled_record()
        
        self.write({
            'state': 'reconciled',
            'reconciled': True,
            'reconciled_date': fields.Datetime.now(),
            'reconciled_by': self.env.user.id,
        })
        
        if reconciled:
            self._create_journal_entry_for_transaction(reconciled)
        
        return True

    def _create_reconciled_record(self):
        self.ensure_one()
        existing = self.env['bank.reconciliation.reconciled'].search([
            ('transaction_id', '=', self.id)
        ], limit=1)
        if existing:
            raise UserError(_('This transaction already has a reconciled record. Cannot reconcile again.'))
        if self.matched_move_line_id.is_bank_reconciled:
            # Statement lines matched together with one entry share its journal item
            owner = self.matched_move_line_id.bank_reconciliation_transaction_id
            if owner.master_id != self.master_id or owner.matched_move_line_id != self.matched_move_line_id:
                raise UserError(_(
                    'The matched journal item (%s) is already reconciled with another bank statement line.'
                ) % self.matched_move_line_id.display_name)
        
        Reconciled = self.env['bank.reconciliation.reconciled']
        vals = {
            'master_id': self.master_id.id,
            'transaction_id': self.id,
            'date': self.date,
            'description': self.description,
            'debit': self.debit or 0.0,
            'credit': self.credit or 0.0,
            'amount': self.amount,
            'account_id': self.account_id.id,
            'matched_move_id': self.matched_move_id.id,
            'matched_move_line_id': self.matched_move_line_id.id,
            'reconciled_by': self.env.user.id,
            'reconciliation_date': fields.Datetime.now(),
            'reference': self.reference,
            'partner_id': self.partner_id.id,
            'confidence_level': self.confidence_level,
            'adjustment_type': self.adjustment_type,
            'match_score': self.match_score,
            'matched_by_amount': self.matched_by_amount,
            'matched_by_reference': self.matched_by_reference,
            'matched_by_partner': self.matched_by_partner,
            'matched_by_invoice': self.matched_by_invoice,
            'matched_by_date': self.matched_by_date,
            'matched_by_description': self.matched_by_description,
            'matched_by_manual': self.matched_by_manual,
            # The matched entry is the accounting entry: nothing else is posted
            'is_posted': self.matched_move_id.state == 'posted',
        }
        reconciled = Reconciled.create(vals)
        self._mark_move_lines_reconciled(self.matched_move_line_id)
        reconciled._create_reconciliation_move()
        return reconciled

    def _create_journal_entry_for_transaction(self, reconciled):
        self.ensure_one()
        if not reconciled:
            return
        if reconciled.is_posted:
            return
        if reconciled.matched_move_id:
            return
        
        journal = self.master_id.journal_id
        if not journal:
            raise UserError(_('No journal found for this reconciliation.'))
        
        move_lines = []
        
        if reconciled.debit > 0:
            move_lines.append((0, 0, {
                'account_id': reconciled.account_id.id,
                'partner_id': reconciled.partner_id.id if reconciled.partner_id else False,
                'debit': reconciled.debit,
                'credit': 0.0,
                'name': _('%s - %s') % (self.master_id.name, self.description[:50]),
                'date': self.date or fields.Date.today(),
                'is_bank_reconciled': True,
                'bank_reconciliation_id': self.master_id.id,
                'bank_reconciliation_date': self.master_id.date,
            }))
            move_lines.append((0, 0, {
                'account_id': self.master_id.posted_account_id.id,
                'partner_id': reconciled.partner_id.id if reconciled.partner_id else False,
                'debit': 0.0,
                'credit': reconciled.debit,
                'name': _('Contra: %s') % self.master_id.posted_account_id.name,
                'date': self.date or fields.Date.today(),
                'is_bank_reconciled': True,
                'bank_reconciliation_id': self.master_id.id,
                'bank_reconciliation_date': self.master_id.date,
            }))
        
        if reconciled.credit > 0:
            move_lines.append((0, 0, {
                'account_id': reconciled.account_id.id,
                'partner_id': reconciled.partner_id.id if reconciled.partner_id else False,
                'debit': 0.0,
                'credit': reconciled.credit,
                'name': _('%s - %s') % (self.master_id.name, self.description[:50]),
                'date': self.date or fields.Date.today(),
                'is_bank_reconciled': True,
                'bank_reconciliation_id': self.master_id.id,
                'bank_reconciliation_date': self.master_id.date,
            }))
            move_lines.append((0, 0, {
                'account_id': self.master_id.posted_account_id.id,
                'partner_id': reconciled.partner_id.id if reconciled.partner_id else False,
                'debit': reconciled.credit,
                'credit': 0.0,
                'name': _('Contra: %s') % self.master_id.posted_account_id.name,
                'date': self.date or fields.Date.today(),
                'is_bank_reconciled': True,
                'bank_reconciliation_id': self.master_id.id,
                'bank_reconciliation_date': self.master_id.date,
            }))
        
        if len(move_lines) < 2:
            raise UserError(_('Cannot create journal entry: Need at least two lines for a balanced entry.'))
        
        total_debit = sum(line[2]['debit'] for line in move_lines)
        total_credit = sum(line[2]['credit'] for line in move_lines)
        if abs(total_debit - total_credit) > 0.01:
            raise UserError(_('Journal entry is not balanced. Debit: %s, Credit: %s') % (total_debit, total_credit))
        
        try:
            move = self.env['account.move'].create({
                'journal_id': journal.id,
                'date': self.date or fields.Date.today(),
                'ref': '%s - %s' % (self.master_id.name, self.reference or self.id),
                'company_id': self.master_id.company_id.id,
                'line_ids': move_lines,
                'narration': _('Bank Reconciliation: %s - Transaction: %s') % (
                    self.master_id.name, self.description[:100]
                ),
                # made by the reconciliation: reversed when the line is unreconciled
                'bank_reconciliation_created_id': self.master_id.id,
                'state': 'draft',
            })
            move.action_post()
            
            reconciled.write({
                'matched_move_id': move.id,
                'is_posted': True,
            })
            
            for line in move.line_ids:
                if line.account_id.id == reconciled.account_id.id:
                    reconciled.journal_line_id = line.id
                    break
            
            self.matched_move_id = move.id
            
        except Exception as e:
            raise UserError(_('Error creating journal entry: %s') % str(e))

    def action_reject_match(self):
        self.ensure_one()
        if self.state == 'reconciled':
            raise UserError(_('Cannot reject a reconciled transaction. Please unreconcile first.'))
        if self.state != 'matched':
            raise UserError(_('Only matched transactions can be rejected.'))
        
        existing_reconciled = self.env['bank.reconciliation.reconciled'].search([
            ('transaction_id', '=', self.id)
        ])
        if existing_reconciled:
            existing_reconciled.unlink()
        
        self.write({
            'state': 'unmatched',
            'matched_move_id': False,
            'matched_move_line_id': False,
            'matched_by_amount': False,
            'matched_by_reference': False,
            'matched_by_partner': False,
            'matched_by_invoice': False,
            'matched_by_date': False,
            'matched_by_description': False,
            'matched_by_manual': False,
            'match_score': 0,
            'confidence_level': 'low',
            'match_details': False,
        })
        return True

    def action_unreconcile(self):
        self.ensure_one()
        if self.state != 'reconciled':
            raise UserError(_('Only reconciled transactions can be unreconciled.'))
        
        reconciled = self.env['bank.reconciliation.reconciled'].search([
            ('transaction_id', '=', self.id)
        ], limit=1)
        if reconciled:
            return reconciled.action_unreconcile()
        
        self._release_move_lines()
        self.write({
            'state': 'matched',
            'reconciled': False,
            'reconciled_date': False,
            'reconciled_by': False,
        })
        return True

    def action_view_related_move(self):
        self.ensure_one()
        if not self.matched_move_id:
            raise UserError(_('No related accounting entry found.'))
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': self.matched_move_id.id,
            'view_mode': 'form',
            'target': 'current'
        }

    def action_view_related_move_line(self):
        self.ensure_one()
        if not self.matched_move_line_id:
            raise UserError(_('No related journal item found.'))
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move.line',
            'res_id': self.matched_move_line_id.id,
            'view_mode': 'form',
            'target': 'current'
        }

    def action_view_reconciliation_move(self):
        self.ensure_one()
        if not self.reconciliation_move_id:
            raise UserError(_('No reconciliation entry found for this line.'))
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': self.reconciliation_move_id.id,
            'view_mode': 'form',
            'target': 'current'
        }

    @api.onchange('debit', 'credit')
    def _onchange_debit_credit(self):
        if self.debit or self.credit:
            self.amount = (self.credit or 0.0) - (self.debit or 0.0)
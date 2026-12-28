from odoo import api, fields, models, _
from odoo.exceptions import UserError
import base64
import csv
import io
import logging
import re
from collections import Counter
from datetime import datetime

from markupsafe import Markup

_logger = logging.getLogger(__name__)

try:
    import xlrd
except ImportError:
    xlrd = None


DATE_FORMATS = ('%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d-%m-%Y', '%d-%b-%Y')

# A cheque or slip number is on the few rows about that cheque or slip. A value on
# more rows than this (account number, branch...) does not tell which row is reversed
MAX_ROWS_SHARING_IDENTIFIER = 5

# Header types of the extra reference columns and the statement line field each fills
EXTRA_REFERENCE_HEADERS = {
    'Reference 1': 'reference_1',
    'Reference 2': 'reference_2',
    'Reference 3': 'reference_3',
    'Reference 4': 'reference_4',
}


def _to_amount(value):
    """Amount of a statement cell: 1,000.00, 1 000.00 or empty. The sign is kept
    (-1,000.00, 1,000.00- or (1,000.00)): see _apply_reversals for what it means"""
    text = re.sub(r'[,\s]', '', str(value or 0))
    negative = text.startswith(('-', '(')) or text.endswith('-')
    try:
        amount = float(text.strip('()').strip('+-') or 0)
    except ValueError:
        return 0.0
    return -amount if negative and amount else amount


def _to_date(text):
    """Date of a statement cell holding text, False when it is not a date"""
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            pass
    return False


def _is_identifier(text):
    """Cheque, slip or transaction numbers, not dates, branch codes or plain words"""
    return len(re.findall(r'\d', text)) >= 4 and not _to_date(text)


def _column_label(position):
    """Position 12 -> '12 (column M)', as the spreadsheet shows it"""
    if position is None or position < 0:
        return _('not set')
    letters, number = '', position
    while number >= 0:
        letters = chr(65 + number % 26) + letters
        number = number // 26 - 1
    return _('%s (column %s)') % (position, letters)


class BankStatementImportWizard(models.TransientModel):
    _name = 'import.bank.statement.wizard'
    _description = 'Bank Statement Import Wizard'

    master_id = fields.Many2one(
        'bank.reconciliation.master',
        string='Reconciliation Master',
        help='If empty, a new master will be created.'
    )

    name = fields.Char(string='Reference', help='Leave empty for auto-sequence')
    date = fields.Date(related='master_id.date', string='Date', store=True)
    
    journal_id = fields.Many2one(related='master_id.journal_id', string='Journal', store=True)
    posted_account_id = fields.Many2one(related='master_id.posted_account_id', string='Posted Account', store=True)
    opening_balance = fields.Monetary(related='master_id.opening_balance', string='Opening Balance', store=True)
    currency_id = fields.Many2one(related='master_id.currency_id', string='Currency', store=True)
    company_id = fields.Many2one(related='master_id.company_id', string='Company', store=True)
    bank_statement_config_id = fields.Many2one(related='master_id.bank_statement_config_id', string='Bank Statement Config', store=True)

    file = fields.Binary(string='File', required=True, attachment=True)
    file_name = fields.Char(string='File Name', required=True)
    file_type = fields.Selection([
        ('csv', 'CSV'),
        ('xls', 'Excel (.xls)'),
        ('xlsx', 'Excel (.xlsx)'),
    ], string='File Type', compute='_compute_file_type', store=False)

    delimiter = fields.Selection([
        (',', 'Comma (,)'),
        (';', 'Semicolon (;)'),
        ('\t', 'Tab'),
    ], string='CSV Delimiter', default=',')

    @api.depends('file_name')
    def _compute_file_type(self):
        for rec in self:
            ext = (rec.file_name or '').lower().split('.')[-1]
            rec.file_type = ext if ext in ('csv', 'xls', 'xlsx') else False

    def action_import(self):
        self.ensure_one()
        if not self.file:
            raise UserError(_('Please select a file to upload.'))

        ext = (self.file_name or '').lower().split('.')[-1]
        if ext == 'csv':
            data = self._parse_csv()
        elif ext in ('xls', 'xlsx'):
            data = self._parse_excel()
        else:
            raise UserError(_('Unsupported file format. Please upload CSV or Excel (.xls/.xlsx).'))

        if not data:
            raise UserError(_('No data found in the file.'))
        self._check_amount_rows(data)
        data, reversal_notes = self._apply_reversals(data)

        master = self._get_or_create_master()
        self._check_duplicate_rows(data, master)

        Transaction = self.env['bank.reconciliation.transaction']
        for row in data:
            vals = {
                'master_id': master.id,
                'date': row.get('Date'),
                'description': row.get('Description', ''),
                'debit': row.get('Debit', 0.0),
                'credit': row.get('Credit', 0.0),
                # No reference must stay empty (not ''), or two same-day lines of
                # the same amount would be rejected as duplicates
                'reference': row.get('Reference') or False,
                'payment_reference': row.get('Payment Reference', ''),
                'invoice_number': row.get('Invoice Number', ''),
            }
            for header, field_name in EXTRA_REFERENCE_HEADERS.items():
                vals[field_name] = row.get(header) or False
            partner_name = row.get('Partner', '')
            if partner_name:
                partner = self.env['res.partner'].search([('name', 'ilike', partner_name)], limit=1)
                if partner:
                    vals['partner_id'] = partner.id
            if not vals['date']:
                raise UserError(_('Date is required for each transaction.'))
            Transaction.create(vals)

        master._compute_transaction_counts()
        master._compute_totals()
        # Keep the uploaded statement on the reconciliation
        master.write({
            'file': self.file,
            'file_name': self.file_name,
            'state': 'uploaded',
        })
        if reversal_notes:
            master.message_post(body=Markup('%s<br/>%s') % (
                _('Reversed amounts in %s:', self.file_name),
                Markup('<br/>').join(reversal_notes),
            ))

    def _apply_reversals(self, data):
        """Negative amounts of the statement. A negative amount among positive ones
        in the same column is a reversal, e.g. a bounced cheque: it and the row it
        reverses are both left out, as the bank does in its totals. When the row it
        reverses is not in the file, it is imported in the other column. When all the
        amounts of a column are negative it is only how the bank writes them, the
        column already tells which it is, and the sign is dropped.

        Returns the rows to import and the notes to keep on the reconciliation."""
        if not data:
            return data, []
        # Oldest first: a row is reversed after it was made
        rows = data if data[0]['Date'] <= data[-1]['Date'] else data[::-1]
        identifiers = {
            row['Row']: {(i, text) for i, text in enumerate(row['Cells']) if _is_identifier(text)}
            for row in rows
        }
        usage = Counter(key for keys in identifiers.values() for key in keys)

        left_out, moved, notes = set(), [], []
        for column, other in (('Debit', 'Credit'), ('Credit', 'Debit')):
            if not any(row[column] > 0 for row in rows):
                for row in rows:
                    row[column] = abs(row[column])
                continue
            for index, row in enumerate(rows):
                if row[column] >= 0:
                    continue
                # The row it reverses has the same amount and shares a number with it:
                # the rarest number first, then the closest row
                original, best = None, None
                for position, candidate in enumerate(rows[:index]):
                    if candidate['Row'] in left_out or round(candidate[column] + row[column], 2):
                        continue
                    shared = [
                        usage[key] for key in identifiers[row['Row']] & identifiers[candidate['Row']]
                        if usage[key] <= MAX_ROWS_SHARING_IDENTIFIER
                    ]
                    if shared and (best is None or (min(shared), index - position) < best):
                        original, best = candidate, (min(shared), index - position)
                amount = '{:,.2f}'.format(row[column])
                if original:
                    left_out |= {row['Row'], original['Row']}
                    notes.append(_(
                        'Row %s (%s): %s %s reverses row %s (%s), both rows were not imported',
                        row['Row'], row['Date'], column, amount, original['Row'], original['Date'],
                    ))
                else:
                    moved.append((row, column, other))
                    notes.append(_(
                        'Row %s (%s): %s %s reverses a row that is not in the file, imported as %s',
                        row['Row'], row['Date'], column, amount, other,
                    ))
        for row, column, other in moved:
            row[other] += -row[column]
            row[column] = 0.0
        return [row for row in data if row['Row'] not in left_out], notes

    def _check_amount_rows(self, data):
        """Every statement line needs a Debit or a Credit amount. Name the rows
        that have none and what was read in their cells: it is nearly always a
        Debit or Credit position pointing at the wrong column."""
        empty_rows = [row for row in data if not row['Debit'] and not row['Credit']]
        if not empty_rows:
            return
        config = self.bank_statement_config_id
        positions = {
            line.header_type_id.name: line.position
            for line in config.bank_statement_header_line_ids
        }
        shown = '\n'.join(
            _('Row %s (%s): Debit read "%s", Credit read "%s"') % (
                row['Row'], row['Date'], row['Debit Text'] or _('empty'), row['Credit Text'] or _('empty')
            )
            for row in empty_rows[:10]
        )
        if len(empty_rows) > 10:
            shown += _('\n... and %s more') % (len(empty_rows) - 10)
        raise UserError(_(
            'These rows have no Debit or Credit amount:\n%s\n\n'
            'The Bank Statement configuration "%s" reads Debit from position %s and Credit from '
            'position %s. Positions start at 0 for the first column of the file (column A). '
            'Check that they point at the Debit and Credit columns.'
        ) % (shown, config.name, _column_label(positions.get('Debit')), _column_label(positions.get('Credit'))))

    def _check_duplicate_rows(self, data, master):
        """A reconciliation cannot hold two lines with the same reference, date
        and amounts. Name the rows of the file that clash, instead of letting the
        import fail on the first one without saying which it is."""
        currency = master.currency_id
        seen = {
            (line.reference, line.date, line.debit, line.credit): _('a line already in this reconciliation')
            for line in master.transaction_ids if line.reference
        }
        clashes = []
        for row in data:
            if not row['Reference']:
                continue
            key = (row['Reference'], row['Date'], currency.round(row['Debit']), currency.round(row['Credit']))
            if key in seen:
                clashes.append(_('Row %s is the same as %s: reference %s, date %s, debit %s, credit %s') % (
                    row['Row'], seen[key], key[0], key[1], key[2], key[3]
                ))
            else:
                seen[key] = _('row %s') % row['Row']
        if clashes:
            shown = '\n'.join(clashes[:10])
            if len(clashes) > 10:
                shown += _('\n... and %s more') % (len(clashes) - 10)
            raise UserError(_(
                'Some rows of the file have the same reference, date and amount as another row:\n%s\n\n'
                'If they are different transactions, the column used as Reference is not unique for '
                'each transaction. In the Bank Statement configuration, set the Reference header to the '
                'column holding the transaction ID, or remove it, then upload again.'
            ) % shown)

    def _get_or_create_master(self):
        if self.master_id:
            return self.master_id
        vals = {
            'date': self.date,
            'journal_id': self.journal_id.id,
            'company_id': self.company_id.id,
            'opening_balance': self.opening_balance or 0.0,
            'state': 'draft',
        }
        if self.name:
            vals['name'] = self.name
        return self.env['bank.reconciliation.master'].create(vals)

    def _parse_csv(self):
        data = []

        try:
            file_content = base64.b64decode(self.file)

            try:
                content = file_content.decode("utf-8")
            except UnicodeDecodeError:
                content = file_content.decode("latin-1")

            rows = list(csv.reader(io.StringIO(content), delimiter=self.delimiter))

            if len(rows) <= 1:
                return []

            config = self.bank_statement_config_id

            if not config:
                raise UserError(_("Please select a Bank Statement Configuration."))

            header_map = {
                line.header_type_id.name: line.position
                for line in config.bank_statement_header_line_ids
            }

            def get(row, key):
                index = header_map.get(key)
                if index is None or index < 0 or index >= len(row):
                    return ""
                return row[index]

            not_identifiers = {header_map.get(key) for key in ("Date", "Description", "Debit", "Credit")}

            for row_number, row in enumerate(rows[1:], start=2):

                date_str = str(get(row, "Date")).strip()

                if not date_str:
                    continue

                date_obj = _to_date(date_str)

                if not date_obj:
                    continue

                debit = _to_amount(get(row, "Debit"))
                credit = _to_amount(get(row, "Credit"))

                data.append({
                    "Row": row_number,
                    "Date": date_obj,
                    "Description": str(get(row, "Description") or "").strip(),
                    "Debit": debit,
                    "Credit": credit,
                    "Debit Text": str(get(row, "Debit")).strip(),
                    "Credit Text": str(get(row, "Credit")).strip(),
                    "Reference": str(get(row, "Reference") or "").strip(),
                    "Payment Reference": str(get(row, "Payment Reference") or "").strip(),
                    "Partner": str(get(row, "Partner") or "").strip(),
                    "Invoice Number": str(get(row, "Invoice Number") or "").strip(),
                    **{header: str(get(row, header) or "").strip() for header in EXTRA_REFERENCE_HEADERS},
                    "Cells": ["" if i in not_identifiers else cell.strip() for i, cell in enumerate(row)],
                })

        except Exception as e:
            raise UserError(_("Error parsing CSV: %s") % str(e))

        return data

    def _parse_excel(self):
        if not xlrd:
            raise UserError(_("Please install xlrd."))

        data = []

        try:
            file_content = base64.b64decode(self.file)
            book = xlrd.open_workbook(file_contents=file_content)
            sheet = book.sheet_by_index(0)

            config = self.bank_statement_config_id

            if not config:
                raise UserError(_("Please select a Bank Statement Configuration."))

            header_map = {
                line.header_type_id.name: line.position
                for line in config.bank_statement_header_line_ids
            }

            def get(row, key):
                index = header_map.get(key)
                if index is None or index < 0 or index >= len(row):
                    return ""
                return row[index].value

            def to_text(value):
                # An ID typed as a number comes back as 12338204.0
                if isinstance(value, float) and value.is_integer():
                    value = int(value)
                return str(value or "").strip()

            def text(row, key):
                return to_text(get(row, key))

            not_identifiers = {header_map.get(key) for key in ("Date", "Description", "Debit", "Credit")}

            for row_no in range(1, sheet.nrows):
                row = sheet.row(row_no)

                date_val = get(row, "Date")
                if not date_val:
                    continue

                if isinstance(date_val, float):
                    try:
                        date_tuple = xlrd.xldate.xldate_as_tuple(
                            date_val,
                            book.datemode
                        )
                        date_obj = datetime(*date_tuple).date()
                    except Exception:
                        continue
                else:
                    date_obj = _to_date(str(date_val))

                    if not date_obj:
                        continue

                debit = _to_amount(get(row, "Debit"))
                credit = _to_amount(get(row, "Credit"))

                data.append({
                    "Row": row_no + 1,
                    "Date": date_obj,
                    "Description": text(row, "Description"),
                    "Debit": debit,
                    "Credit": credit,
                    "Debit Text": str(get(row, "Debit")).strip(),
                    "Credit Text": str(get(row, "Credit")).strip(),
                    "Reference": text(row, "Reference"),
                    "Payment Reference": text(row, "Payment Reference"),
                    "Partner": text(row, "Partner"),
                    "Invoice Number": text(row, "Invoice Number"),
                    **{header: text(row, header) for header in EXTRA_REFERENCE_HEADERS},
                    "Cells": [
                        "" if i in not_identifiers or cell.ctype == xlrd.XL_CELL_DATE else to_text(cell.value)
                        for i, cell in enumerate(row)
                    ],
                })

        except Exception as e:
            raise UserError(_("Error parsing Excel: %s") % str(e))

        return data
from odoo import _, models, fields
from odoo.exceptions import UserError, ValidationError
from datetime import datetime, date
import base64
from io import BytesIO
import logging

_logger = logging.getLogger(__name__)

try:
    import openpyxl
except ImportError:
    openpyxl = None


class ImportMonthlyPlanningWizard(models.TransientModel):
    _name = 'import.monthly.planning.wizard'
    _description = 'Import Plan Lines from Excel'

    monthly_planning_id = fields.Many2one('monthly.planning', string='Plan', required=True, readonly=True)
    file_data = fields.Binary(string='Excel File', required=True)
    file_name = fields.Char(string='File Name')
    clear_existing = fields.Boolean(
        string='Products not in the file: request 0',
        default=True,
        help='If enabled, the products not in the file get a Requested Qty of 0.',
    )

    # ─────────────────── helpers ───────────────────
    def _import_location(self, planning, value):
        """The location of an imported row: its full name (WH/Stock/...), else its
        name, in the planning's warehouse first. Never the first of several
        locations of that name across the country."""
        Location = self.env['stock.location']
        locations = Location.search([('complete_name', '=ilike', value)])
        if not locations:
            locations = Location.search([('name', '=ilike', value)])
            warehouse = planning.warehouse_id
            if len(locations) > 1 and warehouse:
                locations = locations.filtered(lambda l: l.warehouse_id == warehouse) or locations
        if len(locations) != 1:
            raise UserError(_('Location "%(value)s": %(problem)s Use its full name (for example WH/Stock/Livestock).',
                              value=value,
                              problem=_('not found.') if not locations else _('several locations have this name.')))
        return locations

    def _parse_date(self, value):
        if not value:
            return False
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d-%m-%Y', '%Y/%m/%d'):
            try:
                return datetime.strptime(str(value).strip(), fmt).date()
            except (ValueError, TypeError):
                continue
        return False

    def _find_product(self, value):
        if not value:
            return False
        Product = self.env['product.product']
        val = str(value).strip()
        product = Product.search([
            '|', '|',
            ('default_code', '=', val),
            ('barcode', '=', val),
            ('name', '=', val),
        ], limit=1)
        if not product:
            product = Product.search([('name', 'ilike', val)], limit=1)
        return product

    def _match_sheet_to_program(self, sheet_name, programs):
        """The manual program of a sheet: its name or code ("Kitchen",
        "Kitchen Planning", "donation_in_kind"...)."""
        sname = (sheet_name or '').strip().lower()
        for suffix in (' planning', '_planning'):
            if sname.endswith(suffix):
                sname = sname[:-len(suffix)].strip()
        for program in programs:
            if sname in ((program.name or '').strip().lower(), program.code.lower(),
                         program.code.replace('_', ' ').lower()):
                return program
        return None

    # ─────────────────── main action ───────────────────
    def action_import(self):
        """The sheet of the plan's program: its rows (Date, Product, Quantity)
        inside the plan's dates are added up per product into Requested Qty."""
        self.ensure_one()

        if not openpyxl:
            raise ValidationError(_("The 'openpyxl' Python library is required to import Excel files."))

        mp = self.monthly_planning_id
        if mp.plan_kind != 'location' or mp.state != 'draft':
            raise ValidationError(_('Quantities are imported into a Location Plan in Draft.'))
        if mp.program_id.planning_mode == 'auto':
            raise ValidationError(_('%s is planned automatically from its program records: nothing is imported. '
                                    'Set its Planning Mode to Manual or Both to import quantities.',
                                    mp.program_id.name))

        try:
            raw = base64.b64decode(self.file_data)
            wb = openpyxl.load_workbook(BytesIO(raw), data_only=True)
        except Exception as e:
            raise ValidationError(_('Could not read the Excel file:\n%s', e))

        program = mp.program_id
        today = fields.Date.context_today(self)
        skipped = out_of_range = 0
        errors = []
        totals = {}
        found = False
        for sheet_name in wb.sheetnames:
            if self._match_sheet_to_program(sheet_name, program) != program:
                _logger.info("Skipping sheet '%s' (not the program of this plan).", sheet_name)
                continue
            found = True
            sheet = wb[sheet_name]
            for row_idx, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
                if not row or all(c is None or str(c).strip() == '' for c in row):
                    continue
                date_val = row[0] if len(row) > 0 else None
                product_val = row[1] if len(row) > 1 else None
                qty_val = row[2] if len(row) > 2 else None
                if not product_val:
                    skipped += 1
                    continue
                date_obj = self._parse_date(date_val) if date_val not in (None, '') else mp.from_date
                if not date_obj:
                    errors.append(_('[%(sheet)s] Row %(row)s: invalid date "%(value)s"',
                                    sheet=sheet_name, row=row_idx, value=date_val))
                    skipped += 1
                    continue
                if not (mp.from_date <= date_obj <= mp.to_date) or date_obj < today:
                    out_of_range += 1
                    continue
                product = self._find_product(product_val)
                if not product:
                    errors.append(_('[%(sheet)s] Row %(row)s: product not found "%(value)s"',
                                    sheet=sheet_name, row=row_idx, value=product_val))
                    skipped += 1
                    continue
                try:
                    quantity = float(qty_val) if qty_val not in (None, '') else 0.0
                except (ValueError, TypeError):
                    quantity = -1
                if quantity < 0:
                    errors.append(_('[%(sheet)s] Row %(row)s: invalid quantity "%(value)s"',
                                    sheet=sheet_name, row=row_idx, value=qty_val))
                    skipped += 1
                    continue
                totals[product] = totals.get(product, 0.0) + quantity
        if not found:
            raise ValidationError(_('No sheet is named after the program %s.', program.name))

        Line = self.env['monthly.planning.product']
        if self.clear_existing:
            mp.product_line_ids.filtered(lambda l: l.product_id not in totals).write({'requested_qty': 0.0})
        created = updated = 0
        existing = {line.product_id: line for line in mp.product_line_ids}
        for product, quantity in totals.items():
            if product in existing:
                existing[product].write({'requested_qty': quantity})
                updated += 1
            else:
                Line.create({'plan_id': mp.id, 'product_id': product.id, 'requested_qty': quantity})
                created += 1

        lines = [
            _('New products: %s', created),
            _('Updated: %s', updated),
            _('Skipped (invalid / missing data): %s', skipped),
            _('Skipped (outside %(start)s → %(end)s or in the past): %(count)s',
              start=mp.from_date, end=mp.to_date, count=out_of_range),
        ]
        if errors:
            lines += ['', _('Errors:')] + errors[:15]
            if len(errors) > 15:
                lines.append(_('... and %s more', len(errors) - 15))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Excel Import Complete'),
                'message': '\n'.join(lines),
                'type': 'warning' if errors else 'success',
                'sticky': bool(errors),
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

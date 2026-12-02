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
        string='Delete existing lines before import',
        default=True,
        help='If enabled, the manual lines of the programs imported are removed first.',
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
        self.ensure_one()

        if not openpyxl:
            raise ValidationError(_("The 'openpyxl' Python library is required to import Excel files."))

        mp = self.monthly_planning_id
        if mp.state not in ('draft', 'submitted'):
            raise ValidationError(_('Lines are imported into a plan in Draft or Submitted.'))

        try:
            raw = base64.b64decode(self.file_data)
            wb = openpyxl.load_workbook(BytesIO(raw), data_only=True)
        except Exception as e:
            raise ValidationError(_('Could not read the Excel file:\n%s', e))

        # the manual programs of the plan (all of them when it has no focus)
        programs = mp.program_ids.filtered(lambda p: p.kind == 'manual') if mp.program_ids else \
            self.env['planning.program'].search([('kind', '=', 'manual')])
        if not programs:
            raise ValidationError(_('This plan covers no manual program: nothing can be imported.'))

        Line = self.env['planning.line']
        today = fields.Date.context_today(self)
        created = updated = skipped = out_of_range = 0
        errors = []
        cleared = set()

        for sheet_name in wb.sheetnames:
            program = self._match_sheet_to_program(sheet_name, programs)
            if not program:
                _logger.info("Skipping sheet '%s' (no program of this plan).", sheet_name)
                continue
            if self.clear_existing and program.id not in cleared:
                mp.manual_line_ids.filtered(lambda l: l.program_id == program).unlink()
                cleared.add(program.id)
            sheet = wb[sheet_name]
            for row_idx, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
                if not row or all(c is None or str(c).strip() == '' for c in row):
                    continue
                date_val = row[0] if len(row) > 0 else None
                product_val = row[1] if len(row) > 1 else None
                qty_val = row[2] if len(row) > 2 else None
                location_val = row[3] if len(row) > 3 else None
                if not product_val:
                    skipped += 1
                    continue
                date_obj = self._parse_date(date_val)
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
                vals = {'plan_id': mp.id, 'program_id': program.id, 'date': date_obj,
                        'product_id': product.id, 'quantity': quantity}
                if location_val:
                    try:
                        vals['location_id'] = self._import_location(mp, str(location_val).strip()).id
                    except UserError as error:
                        errors.append('[%s] Row %s: %s' % (sheet_name, row_idx, error.args[0]))
                        skipped += 1
                        continue
                existing = Line.search([('plan_id', '=', mp.id), ('is_auto', '=', False),
                                        ('program_id', '=', program.id), ('date', '=', date_obj),
                                        ('product_id', '=', product.id)], limit=1)
                if existing:
                    existing.write({k: v for k, v in vals.items() if k in ('quantity', 'location_id')})
                    updated += 1
                else:
                    Line.create(vals)
                    created += 1

        lines = [
            _('Created: %s', created),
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

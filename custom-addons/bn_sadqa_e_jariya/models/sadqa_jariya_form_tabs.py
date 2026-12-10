from odoo import api, fields, models

from .sadqa_jariya_form import FIELD_TYPES, FORM_SECTIONS, field_name

# The imported portal forms are shown in their tabs as fields of the application
# (<prefix>_<field>, related to the form record), not as a list to open
FORM_TABS = {
    'donee_form': ('donee', 'Donee Form'),
    'officer_form': ('officer', 'Officer Form'),
}

# (field, type) of every portal form field, compared between the donee's form and the officer's
FORM_FIELDS = tuple((field_name(key), field_type) for section in FORM_SECTIONS for key, _label, field_type in section)


def _comparable(value, field_type):
    """What counts as the same answer: text without case / extra spaces, numbers by value, empty = 0"""
    if field_type in ('char', 'text'):
        return ' '.join((value or '').split()).casefold()
    if field_type in ('integer', 'float'):
        return round(value or 0, 2)
    return value or False


def _search_form_tab(submission):
    """Applications by their form of ``submission`` (needed to recompute the
    tab fields when a form changes)."""
    def search(self, operator, value):
        Form = self.env['sadqa.jariya.form'].sudo()
        if operator in ('=', '!=') and not value:
            with_form = Form.search([('submission', '=', submission)]).application_id
            return [('id', 'not in' if operator == '=' else 'in', with_form.ids)]
        forms = Form.search([('submission', '=', submission), ('id', operator, value)])
        return [('id', 'in', forms.application_id.ids)]
    return search


def _form_tab_attrs():
    attrs = {'_inherit': 'sadqa.jariya', '__module__': __name__}
    for prefix, (submission, string) in FORM_TABS.items():
        attrs[f'_search_{prefix}_id'] = _search_form_tab(submission)
        attrs[f'{prefix}_id'] = fields.Many2one('sadqa.jariya.form', string=string, compute='_compute_form_tab_ids',
                                                search=f'_search_{prefix}_id')
        attrs[f'{prefix}_form_kind'] = fields.Char(related=f'{prefix}_id.form_kind', string=f'Portal Form Kind ({string})')
        for section in FORM_SECTIONS:
            for key, label, field_type in section:
                attrs[f'{prefix}_{field_name(key)}'] = FIELD_TYPES[field_type](related=f'{prefix}_id.{field_name(key)}', string=f'{label} ({string})')

    @api.depends('form_ids.submission')
    def _compute_form_tab_ids(self):
        for rec in self:
            for prefix, (submission, _string) in FORM_TABS.items():
                # after a reopened inquiry: the latest officer form
                rec[f'{prefix}_id'] = rec.form_ids.filtered(lambda f: f.submission == submission).sorted('id')[-1:]

    attrs['_compute_form_tab_ids'] = _compute_form_tab_ids

    # ',field,field,' of the answers that differ between the donee's form and the (latest) officer's,
    # shown in red on both tabs: "',institution_name,' in form_difference_names"
    attrs['form_difference_names'] = fields.Char('Donee / Officer Differences', compute='_compute_form_difference_names')

    @api.depends('form_ids')
    def _compute_form_difference_names(self):
        for rec in self:
            donee, officer = rec.donee_form_id, rec.officer_form_id
            names = [name for name, field_type in FORM_FIELDS
                     if donee and officer and _comparable(donee[name], field_type) != _comparable(officer[name], field_type)]
            rec.form_difference_names = ',%s,' % ','.join(names) if names else False

    attrs['_compute_form_difference_names'] = _compute_form_difference_names
    return attrs


SadqaJariyaFormTabs = type('SadqaJariyaFormTabs', (models.Model,), _form_tab_attrs())

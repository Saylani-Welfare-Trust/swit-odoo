# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ResPartner(models.Model):
    """Programmes a contact is registered for (the Record Search tags:
    Welfare, Microfinance, Medical ...) and the fields each of them requires."""
    _inherit = 'res.partner'

    # ',name,' list, tested by the profile form: "',cnic_no,' in profile_required_field_names"
    profile_required_field_names = fields.Char(
        'Fields Required to Register', compute='_compute_profile_required_field_names', store=True)
    registered_program_ids = fields.Many2many(
        'res.partner.category', string='Registered In', compute='_compute_registered_program_ids',
        help="Programmes (Record Search tags) this contact has: one tag per module it applied to.")
    registered_program_count = fields.Integer(
        'Programmes', compute='_compute_registered_program_count', store=True,
        help="Number of programmes (Welfare, Microfinance, Medical ...) this contact applied to.")

    @api.depends('category_id', 'category_id.registration_required_field_ids')
    def _compute_profile_required_field_names(self):
        for rec in self:
            names = rec.category_id.mapped('registration_required_field_ids.name')
            rec.profile_required_field_names = ',' + ','.join(names) + ',' if names else False

    @api.depends('category_id', 'category_id.registration_program_code')
    def _compute_registered_program_ids(self):
        for rec in self:
            rec.registered_program_ids = rec.category_id.filtered('registration_program_code')

    # stored (searchable, sortable) unlike the list: its own compute
    @api.depends('category_id', 'category_id.registration_program_code')
    def _compute_registered_program_count(self):
        for rec in self:
            rec.registered_program_count = len(rec.category_id.filtered('registration_program_code'))

    # ------------------------------------------------------------------
    def _program_missing_fields(self):
        """{tag: [field labels]} of the required fields still empty, among
        those the profile form shows this contact (a CNIC field is not asked
        of someone without a CNIC)."""
        self.ensure_one()
        Data = self.env['profile.donation.report.data']
        nodes = {}
        for node in Data._profile_form_arch().iter('field'):
            nodes.setdefault(node.get('name'), node)
        missing = {}
        for tag in self.category_id.filtered('registration_required_field_ids'):
            for field in tag.registration_required_field_ids:
                name = field.name
                if name not in self._fields:
                    continue
                node = nodes.get(name)
                if node is not None and not Data._visible(self, node.get('invisible')):
                    continue
                value = self[name]
                if self._fields[name].type in ('integer', 'float', 'monetary'):
                    filled = value not in (False, None)
                else:
                    filled = bool(value)
                if not filled:
                    missing.setdefault(tag, []).append(field.field_description)
        return missing

    def _check_program_required_fields(self):
        for rec in self:
            missing = rec._program_missing_fields()
            if missing:
                raise ValidationError(_('%(contact)s cannot be registered yet. Please fill in:\n%(fields)s') % {
                    'contact': rec.display_name,
                    'fields': '\n'.join('• %s: %s' % (tag.name, ', '.join(labels)) for tag, labels in missing.items()),
                })

    def _profile_form_missing_fields(self):
        """Labels of the fields the profile form requires of this contact
        (its own rules, e.g. CNIC, Gender, Father Name of an individual
        donee) that are still empty. The form enforces them when it is
        saved; a register from the list does not go through the form."""
        self.ensure_one()
        Data = self.env['profile.donation.report.data']
        missing = []
        for node in Data._profile_form_arch().iter('field'):
            name = node.get('name')
            if (name not in self._fields or name in missing or node.xpath('ancestor::field')
                    or not node.get('required') or not Data._allowed(node)):
                continue
            # required = the expression is true (_visible answers "not true")
            if Data._visible(self, node.get('required')) or not Data._visible(self, node.get('invisible')):
                continue
            # nor on a page / group the form hides from this contact
            if any(not Data._visible(self, parent.get('invisible')) for parent in node.iterancestors()):
                continue
            if self._fields[name].type in ('integer', 'float', 'monetary', 'boolean'):
                continue
            if not self[name]:
                missing.append(name)
        return [self._fields[name].string for name in missing]

    def _check_form_required_fields(self):
        errors = []
        for rec in self:
            labels = rec._profile_form_missing_fields()
            if labels:
                errors.append('• %s: %s' % (rec.display_name, ', '.join(labels)))
        if errors:
            raise ValidationError(_('Please open these profiles and fill in:\n%s') % '\n'.join(errors))

    def _register_one(self):
        if not self._skip_required_fields():
            self._check_program_required_fields()
        return super()._register_one()

    def action_bulk_register_donee(self):
        # registered from the list: the form's required fields are checked here
        self.filtered(lambda r: r.state != 'register')._check_form_required_fields()
        return super().action_bulk_register_donee()

    # ------------------------------------------------------------------
    def action_record_search_pick(self):
        """Record Search found several contacts: this is the one. It gets the
        role and programme tags of the search, then opens."""
        self.ensure_one()
        wizard = self.env['confirm.search'].browse(self.env.context.get('confirm_search_id')).exists()
        if not wizard:
            return self._profile_form_popup()
        try:
            with self.env.cr.savepoint():
                wizard._add_search_tags(self)
        except ValidationError as error:
            raise ValidationError(_(
                'The programme tag could not be added to "%(name)s":\n%(error)s\n\n'
                'Several contacts are the same person: merge them first (Contacts, select them, Action > Merge), '
                'then search again.', name=self.display_name, error=error.args[0])) from error
        return wizard._form_action(self)

    def _profile_form_popup(self):
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'res.partner',
            'view_mode': 'form',
            'view_id': self.env.ref('bn_profile_management.profile_management_view_form').id,
            'res_id': self.id,
            'target': 'new',
        }

import re

from odoo import _, api, fields, models, Command
from odoo.exceptions import ValidationError
from odoo.osv import expression


class ResPartner(models.Model):
    _inherit = 'res.partner'

    @api.model
    def _mh_patient_tags(self):
        """(Donee, Individual, Medical) partner tags; "Medical" is the patient tag"""
        return (
            self.env.ref('bn_profile_management.donee_partner_category'),
            self.env.ref('bn_profile_management.individual_partner_category'),
            self.env.ref('bn_profile_management.medical_patient_partner_category'),
        )

    @api.model
    def _mh_patient_domain(self):
        """Patients: registered donees tagged Medical"""
        donee_tag, _individual_tag, medical_tag = self._mh_patient_tags()
        return [
            ('category_id', 'in', donee_tag.ids),
            ('category_id', 'in', medical_tag.ids),
            ('state', '=', 'register'),
        ]

    @api.model
    def _mh_patient_search_domain(self, term):
        """Patients matching the term on name, mobile, CNIC (with or without dashes) or registration ID"""
        term = (term or '').strip()
        if not term:
            return self._mh_patient_domain()
        term_domains = [
            [('name', 'ilike', term)],
            [('mobile', 'ilike', term)],
            [('cnic_no', 'ilike', term)],
            [('primary_registration_id', 'ilike', term)],
        ]
        digits = re.sub(r'\D', '', term)
        if len(digits) == 13:
            term_domains.append([('cnic_no', '=', self._mh_format_cnic(digits))])
        return expression.AND([self._mh_patient_domain(), expression.OR(term_domains)])

    @api.model
    def _mh_find_contacts(self, field, value):
        """The contact with this mobile or CNIC, whatever its tags. Contacts made before the
        one-contact rule may share it: the patient comes first, then the donee, then the donor."""
        domain = [(field, '=', value)]
        if field == 'mobile':
            # what the one-contact rule compares (see _check_duplicate_person)
            domain += [('parent_id', '=', False), ('country_code_id', '=', self.env.ref('base.pk').id)]
        donee_tag, _individual_tag, medical_tag = self._mh_patient_tags()
        donor_tag = self.env.ref('bn_profile_management.donor_partner_category')

        def rank(partner):
            tags = partner.category_id
            if donee_tag in tags:
                return 0 if medical_tag in tags else 1
            return 2 if donor_tag in tags else 3

        return self.sudo().with_context(active_test=True).search(domain).sorted(rank)

    @api.model
    def _mh_register_patient(self, vals):
        """Register a patient with name, date of birth, and a mobile number or a CNIC (one is enough).

        The contact who already has this CNIC, else this mobile, is the same person: it becomes the
        patient and is returned instead of a duplicate. A donee gets the Medical tag, a donor Donee
        and Medical, any other contact the tags of a new patient (Donee, Individual, Medical).
        Runs as superuser: the counters usually have no rights on donee profiles (see edit_donor_rule).

        :return: (patient, existing)
        """
        name = (vals.get('name') or '').strip()
        mobile = (vals.get('mobile') or '').strip()
        cnic_no = (vals.get('cnic_no') or '').strip()
        try:
            date_of_birth = fields.Date.to_date(vals.get('date_of_birth') or False)
        except ValueError:
            date_of_birth = False

        if not name:
            raise ValidationError(_("Please enter the patient's name."))
        if not mobile and not cnic_no:
            raise ValidationError(_("Please enter the contact number or the CNIC."))
        if mobile:
            mobile = re.sub(r'\D', '', mobile)
            if len(mobile) == 11 and mobile.startswith('0'):
                mobile = mobile[1:]
            if len(mobile) != 10:
                raise ValidationError(_("Contact number must contain exactly 10 digits."))
        if cnic_no:
            digits = re.sub(r'\D', '', cnic_no)
            if len(digits) != 13:
                raise ValidationError(_("CNIC must contain 13 digits (XXXXX-XXXXXXX-X)."))
            cnic_no = self._mh_format_cnic(digits)
        if not date_of_birth:
            raise ValidationError(_("Please enter a valid date of birth."))
        if date_of_birth > fields.Date.context_today(self):
            raise ValidationError(_("Date of birth cannot be in the future."))

        Partner = self.sudo()
        donee_tag, individual_tag, medical_tag = self._mh_patient_tags()

        found = Partner._mh_find_contacts('cnic_no', cnic_no) if cnic_no else Partner.browse()
        if mobile and not found[:1].mobile:
            by_mobile = Partner._mh_find_contacts('mobile', mobile)
            if not found and not (cnic_no and by_mobile[:1].cnic_no):
                found = by_mobile
            elif by_mobile and by_mobile[:1] != found[:1]:
                # someone else's number (a relative's ...): never tag that person instead
                raise ValidationError(_(
                    'Contact number %(mobile)s belongs to "%(name)s", not to the person with CNIC %(cnic)s.\n'
                    'Correct it, or leave the contact number empty to register with the CNIC only.',
                    mobile=mobile, name=by_mobile[:1].name, cnic=cnic_no))

        existing = found[:1]
        if existing:
            tags = existing.category_id
            if donee_tag in tags:
                new_tags = medical_tag
            elif self.env.ref('bn_profile_management.donor_partner_category') in tags:
                new_tags = donee_tag | medical_tag
            else:
                new_tags = donee_tag | individual_tag | medical_tag
            if len(found) > 1 and new_tags - tags:
                # the one-contact rule refuses new tags on them
                raise ValidationError(_(
                    'Several contacts have this contact number or CNIC: %s.\n'
                    'Merge them first (Contacts, select them, Action > Merge), then register the patient again.',
                    ', '.join('"%s"' % partner.name for partner in found)))
            existing._add_person_tags(new_tags)
            missing = {key: value for key, value in (
                ('mobile', mobile), ('cnic_no', cnic_no), ('date_of_birth', date_of_birth))
                if value and not existing[key]}
            if missing:
                existing._profile_write(missing)
            # not registered yet, or registered but without the ID of its new Donee tag
            if existing.state != 'register' or existing._pattern_tags_without_id():
                existing.action_register()
            return existing, True

        patient = Partner.create({
            'name': name,
            'mobile': mobile or False,
            'cnic_no': cnic_no or False,
            'date_of_birth': date_of_birth,
            'category_id': [Command.set((donee_tag | individual_tag | medical_tag).ids)],
        })
        patient.action_register()
        return patient, False

    @api.model
    def _mh_tag_existing_patients(self):
        """Customers of the Medical & Health POS who are registered donees get the
        patient tag. Patients registered before it existed carry the donee tag that
        is now "Medical Equipment". Running it again adds nothing."""
        donee_tag, _individual_tag, patient_tag = self._mh_patient_tags()
        self.env.cr.execute("""
            INSERT INTO res_partner_res_partner_category_rel (partner_id, category_id)
            SELECT DISTINCT po.partner_id, %(patient)s
              FROM pos_order po
              JOIN pos_session ps ON ps.id = po.session_id
              JOIN pos_config pc ON pc.id = ps.config_id
              JOIN res_partner_res_partner_category_rel d
                ON d.partner_id = po.partner_id AND d.category_id = %(donee)s
             WHERE pc.is_medical_pos
               AND NOT EXISTS (SELECT 1 FROM res_partner_res_partner_category_rel r
                                WHERE r.partner_id = po.partner_id AND r.category_id = %(patient)s)
        """, {'patient': patient_tag.id, 'donee': donee_tag.id})
        if self.env.cr.rowcount:
            self.invalidate_model(['category_id'])

    @api.model
    def _mh_format_cnic(self, digits):
        return f'{digits[:5]}-{digits[5:12]}-{digits[12:]}'

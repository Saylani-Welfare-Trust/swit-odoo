from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDonorMobileOrCnic(TransactionCase):
    """A donor needs a Mobile No. or a CNIC, whichever screen creates it.
    Donors saved before the rule keep working for their other edits."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.donor = ref('bn_profile_management.donor_partner_category')
        cls.individual = ref('bn_profile_management.individual_partner_category')
        cls.corporate = ref('bn_profile_management.coorporate_institute_partner_category')
        cls.donee = ref('bn_profile_management.donee_partner_category')
        cls.Partner = cls.env['res.partner']

    def _donor(self, **vals):
        return self.Partner.create(dict({
            'name': 'DMC Donor', 'category_id': [(6, 0, (self.donor | self.individual).ids)]}, **vals))

    def _refused(self, func, *args, **kwargs):
        with self.assertRaisesRegex(ValidationError, "Mobile No. or CNIC"), self.env.cr.savepoint():
            func(*args, **kwargs)
            self.env.flush_all()

    def test_new_donor_needs_mobile_or_cnic(self):
        self._refused(self._donor)
        self._refused(self._donor, mobile='  ')
        self.assertTrue(self._donor(mobile='3011112222'), 'Individual with a mobile only')
        corporate = self.Partner.create({'name': 'DMC Corp', 'cnic_no': '42101-1111111-1', 'category_id': [
            (6, 0, (self.donor | self.corporate).ids)]})
        self.assertTrue(corporate, 'Corporate with a CNIC only')

    def test_clearing_the_last_number_is_refused(self):
        donor = self._donor(mobile='3011112223', cnic_no='42101-2222222-2')
        donor.mobile = False                       # still has the CNIC
        self._refused(donor.write, {'cnic_no': False})
        self.env.invalidate_all()
        self.assertEqual(donor.cnic_no, '42101-2222222-2')

    def test_donor_tag_on_a_contact_with_neither(self):
        donee = self.Partner.create({'name': 'DMC Donee', 'category_id': [(6, 0, (self.donee | self.individual).ids)]})
        self.assertTrue(donee, 'not a donor: no number needed')
        self._refused(donee.write, {'category_id': [(4, self.donor.id)]})
        donee.mobile = '3011112224'
        donee.write({'category_id': [(4, self.donor.id)]})
        self.assertIn(self.donor, donee.category_id)

    def test_addresses_of_a_donor_are_exempt(self):
        company = self._donor(name='DMC Company', is_company=True, mobile='3011112225')
        address = self.Partner.create({'name': 'DMC Branch', 'parent_id': company.id, 'type': 'other',
                                       'category_id': [(6, 0, self.donor.ids)]})
        self.assertFalse(address.donor_missing_contact)

    def test_donors_saved_before_the_rule(self):
        legacy = self._donor(mobile='3011112226')
        self.env.cr.execute("UPDATE res_partner SET mobile = NULL WHERE id = %s", [legacy.id])
        self.env.invalidate_all()
        # other edits still work; the form shows a note and the filter lists it
        legacy.email = 'dmc.legacy@example.com'
        self.assertTrue(legacy.donor_missing_contact)
        found = self.Partner.search([('donor_missing_contact', '=', True)])
        self.assertIn(legacy, found)
        self.assertNotIn(legacy, self.Partner.search([('donor_missing_contact', '=', False)]))
        self.assertFalse(found.filtered('mobile') or found.filtered('cnic_no'))
        # archived ones are not asked for (the filter shows active contacts only)
        legacy.mobile = '3011112226'
        self.assertFalse(legacy.donor_missing_contact)
        self.assertNotIn(legacy, self.Partner.search([('donor_missing_contact', '=', True)]))

    def test_form_and_filter_views(self):
        form = self.env.ref('bn_profile_management.profile_management_view_form')
        search = self.env.ref('bn_profile_management.profile_management_view_search')
        self.assertIn('filter_donor_missing_contact', search.arch)
        self.assertIn('donor_missing_contact', form.arch)

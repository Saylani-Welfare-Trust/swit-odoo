from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPosDonorForm(TransactionCase):
    """The POS donor form: a donor needs a Mobile No. or a CNIC; the phone code
    it sends is a phone code; editing a donor keeps its other tags."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.donor = ref('bn_profile_management.donor_partner_category')
        cls.individual = ref('bn_profile_management.individual_partner_category')
        cls.corporate = ref('bn_profile_management.coorporate_institute_partner_category')
        cls.donee = ref('bn_profile_management.donee_partner_category')
        cls.pakistan = ref('base.pk')
        cls.Partner = cls.env['res.partner']

    def test_new_donor_needs_mobile_or_cnic(self):
        with self.assertRaisesRegex(ValidationError, "Mobile No. or CNIC"), self.env.cr.savepoint():
            self.Partner.create_from_ui({'name': 'PDF Nobody', 'donor_type': 'individual', 'country_code_id': '92'})
        partner = self.Partner.browse(self.Partner.create_from_ui({
            'name': 'PDF Corporate', 'donor_type': 'coorporate', 'cnic_no': '42101-3333333-3', 'country_code_id': ''}))
        self.assertEqual(partner.category_id, self.donor | self.corporate)
        self.assertEqual(partner.country_code_id, self.pakistan, 'nothing chosen: Pakistan')

    def test_phone_code_is_not_a_country_id(self):
        guinea_bissau = self.env['res.country'].browse(92)
        partner = self.Partner.browse(self.Partner.create_from_ui({
            'name': 'PDF Karachi', 'donor_type': 'individual', 'mobile': '3021112222', 'country_code_id': '92'}))
        self.assertEqual(partner.country_code_id, self.pakistan, 'code 92 is Pakistan, not %s' % guinea_bissau.name)
        self.assertEqual(partner.country_id, self.pakistan)
        uae = self.env.ref('base.ae')
        partner.create_from_ui({'id': partner.id, 'name': partner.name, 'country_code_id': '971'})
        self.assertEqual(partner.country_code_id, uae)

    def test_phone_code_of_several_countries(self):
        uk = self.env.ref('base.uk')
        sharing = self.env['res.country'].search([('phone_code', '=', 44)])
        self.assertGreater(len(sharing), 1, '44: United Kingdom, Guernsey, Jersey ...')
        self.Partner.create({'name': 'PDF UK Contact', 'mobile': '7700900123', 'country_code_id': uk.id})
        donor = self.Partner.browse(self.Partner.create_from_ui({
            'name': 'PDF London', 'donor_type': 'individual', 'mobile': '7700900124', 'country_code_id': '44'}))
        self.assertEqual(donor.country_code_id, uk, 'the one most contacts have')
        # a donor keeps its own country of that code
        other = (sharing - uk)[0]
        donor.country_code_id = other
        donor.create_from_ui({'id': donor.id, 'name': donor.name, 'country_code_id': '44'})
        self.assertEqual(donor.country_code_id, other)

    def test_returning_donor_found_by_mobile(self):
        """A donor typed again on the POS (same mobile, code 92) is the same person."""
        first = self.Partner.browse(self.Partner.create_from_ui({
            'name': 'PDF Returning', 'donor_type': 'individual', 'mobile': '3021112230', 'country_code_id': '92'}))
        again = self.Partner.create_from_ui({
            'name': 'PDF Returning', 'donor_type': 'individual', 'mobile': '3021112230', 'country_code_id': '92'})
        self.assertEqual(again, first.id)

    def test_editing_keeps_other_tags_and_numbers(self):
        partner = self.Partner.create({
            'name': 'PDF Both', 'mobile': '3021112223', 'cnic_no': '42101-4444444-4',
            'category_id': [(6, 0, (self.donor | self.individual | self.donee).ids)]})
        self.Partner.create_from_ui({'id': partner.id, 'name': 'PDF Both', 'mobile': '3021112223',
                                     'cnic_no': '42101-4444444-4', 'donor_type': 'coorporate',
                                     'country_code_id': ''})
        self.assertEqual(partner.category_id, self.donor | self.corporate | self.donee,
                         'the donor type is swapped, the Donee tag kept')
        self.assertEqual(partner.country_code_id, self.pakistan)
        # clearing both numbers on the POS is refused
        with self.assertRaisesRegex(ValidationError, "Mobile No. or CNIC"), self.env.cr.savepoint():
            self.Partner.create_from_ui({'id': partner.id, 'name': 'PDF Both', 'mobile': '', 'cnic_no': ''})
            self.env.flush_all()

    def test_donor_form_checks_the_numbers(self):
        """The POS refuses it before sending (also offline)."""
        from odoo.modules.module import get_module_resource
        path = get_module_resource('bn_pos_customization', 'static/src/override/app/partner_editor',
                                   'partner_editor.js')
        with open(path) as source:
            js = source.read()
        self.assertIn("Please enter the donor's Mobile No. or CNIC.", js)
        self.assertIn('this.changes.cnic_no = partner.cnic_no || ""', js)

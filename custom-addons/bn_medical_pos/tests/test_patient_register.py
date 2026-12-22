from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPatientRegister(TransactionCase):
    """A patient needs a mobile number or a CNIC, one is enough. Whoever already has it becomes the
    patient: a donee gets the Medical tag, a donor Donee and Medical."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        def tag(name):
            return cls.env.ref('bn_profile_management.%s_partner_category' % name)
        cls.donor, cls.donee, cls.medical = tag('donor'), tag('donee'), tag('medical_patient')
        cls.individual, cls.institute = tag('individual'), tag('coorporate_institute')
        cls.Partner = cls.env['res.partner']

    def _contact(self, name, tags, register=True, **vals):
        contact = self.Partner.create({
            'name': name, 'date_of_birth': '1985-05-05', 'category_id': [(6, 0, tags.ids)], **vals})
        if register:
            contact.action_register()
        return contact

    def _register(self, **vals):
        return self.Partner._mh_register_patient({'name': 'Typed Name', 'date_of_birth': '1990-01-01', **vals})

    def assertRefused(self, message, **vals):
        count = self.Partner.search_count([])
        with self.assertRaises(ValidationError) as error, self.env.cr.savepoint():
            self._register(**vals)
        self.assertIn(message, str(error.exception))
        self.assertEqual(self.Partner.search_count([]), count)

    def assertIsPatient(self, contact):
        self.assertTrue(contact.filtered_domain(self.Partner._mh_patient_domain()))
        self.env.flush_all()
        self.assertTrue(self.env['mh.patient'].search([('partner_id', '=', contact.id)]), 'in the Patients list')

    # -- a mobile number or a CNIC --------------------------------------------

    def test_mobile_without_cnic(self):
        patient, existing = self._register(mobile='03017000001')
        self.assertFalse(existing)
        self.assertEqual((patient.mobile, patient.cnic_no), ('3017000001', False))
        self.assertEqual(patient.category_id, self.donee | self.individual | self.medical)
        self.assertIsPatient(patient)

    def test_cnic_without_mobile(self):
        patient, existing = self._register(cnic_no='4210170000021', mobile='')
        self.assertFalse(existing)
        self.assertEqual((patient.mobile, patient.cnic_no), (False, '42101-7000002-1'))
        self.assertIsPatient(patient)
        other, existing = self._register(cnic_no='42101-7000003-1')
        self.assertFalse(existing, 'two patients without a mobile are two persons')
        self.assertNotEqual(other, patient)

    def test_neither_or_wrong(self):
        self.assertRefused('contact number or the CNIC')
        self.assertRefused('contact number or the CNIC', mobile=' ', cnic_no=False)
        self.assertRefused('exactly 10 digits', mobile='12', cnic_no='42101-7000004-1')
        self.assertRefused('exactly 10 digits', mobile='abc', cnic_no='42101-7000004-1')
        self.assertRefused('13 digits', mobile='3017000004', cnic_no='42101')

    def test_register_window(self):
        window = Form(self.env['mh.patient.register.wizard'])
        window.name = 'Window Patient'
        window.date_of_birth = '1990-01-01'
        with self.assertRaises(AssertionError):
            window.save()
        window.mobile = '3017000005'
        action = window.save().action_register()
        self.assertEqual(self.Partner.browse(action['res_id']).mobile, '3017000005')
        window = Form(self.env['mh.patient.register.wizard'])
        window.name = 'Typed Again'
        window.date_of_birth = '1990-01-01'
        window.cnic_no = '42101-7000005-1'
        action = window.save().action_register()
        self.assertEqual(self.Partner.browse(action['res_id']).cnic_no, '42101-7000005-1')

    # -- the person is known already ------------------------------------------

    def test_donee_gets_the_medical_tag_only(self):
        by_mobile = self._contact('Donee A', self.donee | self.institute, mobile='3017000010')
        by_cnic = self._contact('Donee B', self.donee | self.individual, mobile='3017000011', cnic_no='42101-7000011-1')
        for donee, vals in ((by_mobile, {'mobile': '03017000010'}), (by_cnic, {'cnic_no': '4210170000111'})):
            before, ids, name = donee.category_id, donee.registration_ids, donee.name
            patient, existing = self._register(**vals)
            self.assertTrue(existing)
            self.assertEqual(patient, donee, 'no second contact')
            self.assertEqual(donee.category_id, before | self.medical)
            self.assertEqual(donee.registration_ids, ids)
            self.assertEqual((donee.name, str(donee.date_of_birth)), (name, '1985-05-05'), 'not overwritten')
            self.assertIsPatient(donee)
        self.assertEqual(by_cnic.mobile, '3017000011')

    def test_donor_gets_donee_and_medical(self):
        by_mobile = self._contact('Donor A', self.donor | self.individual, mobile='3017000020')
        by_cnic = self._contact('Donor B', self.donor | self.institute, cnic_no='42101-7000021-1')
        not_registered = self._contact('Donor C', self.donor | self.individual, register=False, mobile='3017000022',
                                       date_of_birth=False)
        for donor, vals in ((by_mobile, {'mobile': '3017000020'}), (by_cnic, {'cnic_no': '42101-7000021-1'}),
                            (not_registered, {'mobile': '3017000022', 'cnic_no': '42101-7000022-1'})):
            before = donor.category_id
            patient, existing = self._register(**vals)
            self.assertTrue(existing)
            self.assertEqual(patient, donor, 'no second contact')
            self.assertEqual(donor.category_id, before | self.donee | self.medical)
            self.assertIn(self.donee, donor.registration_ids.category_id, 'its Donee registration ID')
            self.assertIsPatient(donor)
        self.assertEqual((not_registered.cnic_no, str(not_registered.date_of_birth)), ('42101-7000022-1', '1990-01-01'),
                         'what was missing is filled in')

    def test_other_contact_gets_the_tags_of_a_new_patient(self):
        contact = self.Partner.create({'name': 'Plain Contact', 'mobile': '3017000030'})
        patient, existing = self._register(mobile='3017000030')
        self.assertTrue(existing)
        self.assertEqual(patient, contact)
        self.assertEqual(contact.category_id, self.donee | self.individual | self.medical)
        self.assertIsPatient(contact)

    def test_patient_registered_again(self):
        patient, _existing = self._register(mobile='3017000031')
        again, existing = self._register(mobile='3017000031', cnic_no='42101-7000031-1')
        self.assertTrue(existing)
        self.assertEqual(again, patient)
        self.assertEqual(patient.cnic_no, '42101-7000031-1', 'the CNIC given later is added')

    def test_number_of_someone_else(self):
        relative = self._contact('Relative', self.donor | self.individual, mobile='3017000040', cnic_no='42101-7000040-1')
        self.assertRefused('belongs to "Relative"', mobile='3017000040', cnic_no='42101-7000041-1')
        no_mobile = self._contact('No Mobile', self.donee | self.individual, cnic_no='42101-7000042-1')
        self.assertRefused('belongs to "Relative"', mobile='3017000040', cnic_no='42101-7000042-1')
        self.assertFalse(self.medical & (relative | no_mobile).category_id, 'nobody is tagged by mistake')
        patient, existing = self._register(cnic_no='42101-7000041-1')
        self.assertFalse(existing, 'registered with the CNIC only')
        self.assertFalse(patient.mobile)

    def test_contacts_sharing_a_number_from_before(self):
        """Made before the one-contact rule: the patient is found first, else they must be merged."""
        donor = self._contact('A Donor', self.donor | self.individual, mobile='3017000050')
        donee = self._contact('B Donee', self.donee | self.individual, mobile='3017000051')
        self.env.cr.execute('UPDATE res_partner SET mobile = %s WHERE id = %s', ('3017000050', donee.id))
        self.Partner.invalidate_model(['mobile'])
        self.assertEqual(self.Partner._mh_find_contacts('mobile', '3017000050'), donee | donor)
        self.assertEqual(self.Partner._mh_find_contacts('mobile', '3017000050')[0], donee)
        self.assertRefused('Merge them first', mobile='3017000050')
        self.env.cr.execute('INSERT INTO res_partner_res_partner_category_rel (partner_id, category_id) VALUES (%s, %s)',
                            (donee.id, self.medical.id))
        self.Partner.invalidate_model(['category_id'])
        patient, existing = self._register(mobile='3017000050')
        self.assertTrue(existing)
        self.assertEqual(patient, donee, 'already the patient: nothing to merge for the counter')

    def test_cashier_without_rights_on_donees(self):
        groups = ['base.group_user', 'point_of_sale.group_pos_user', 'bn_medical_pos.group_medical_user']
        cashier = self.env['res.users'].create({
            'name': 'MH Cashier', 'login': 'mh_register_cashier',
            'groups_id': [(6, 0, [self.env.ref(group).id for group in groups])]})
        donee = self._contact('Donee C', self.donee | self.individual, mobile='3017000060')
        donor = self._contact('Donor D', self.donor | self.individual, mobile='3017000061')
        Partner = self.Partner.with_user(cashier)
        for contact in (donee, donor):
            patient, existing = Partner._mh_register_patient({
                'name': 'Typed Name', 'date_of_birth': '1990-01-01', 'mobile': contact.mobile})
            self.assertTrue(existing)
            self.assertEqual(patient.id, contact.id)
            self.assertIsPatient(contact)

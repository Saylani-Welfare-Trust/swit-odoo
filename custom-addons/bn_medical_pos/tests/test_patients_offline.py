from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class TestPatientsOffline(TransactionCase):
    """A Medical & Health counter keeps its patients to find them offline; a
    patient registered offline travels with its orders and is registered by
    the server, once, as the counter does online."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        journal = env['account.journal'].create({'name': 'MHO Cash', 'code': 'MHOC', 'type': 'cash'})
        cls.cash = env['pos.payment.method'].create({'name': 'MHO Cash', 'journal_id': journal.id})
        cls.config = env['pos.config'].create({
            'name': 'MHO Counter', 'is_medical_pos': True, 'payment_method_ids': [(6, 0, cls.cash.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        other_config = env['pos.config'].create({'name': 'MHO Donations', 'payment_method_ids': [(6, 0, env[
            'pos.payment.method'].create({'name': 'MHO Cash 2', 'journal_id': env['account.journal'].create(
                {'name': 'MHO Cash 2', 'code': 'MHO2', 'type': 'cash'}).id}).ids)]})
        cls.other_session = env['pos.session'].create({'config_id': other_config.id, 'user_id': env.uid})
        cls.service = env['product.product'].create({'name': 'MHO Consultation', 'detailed_type': 'service',
                                                     'available_in_pos': True, 'taxes_id': [(5,)]})
        cls.n = 0

    def _patient(self, name, mobile, cnic):
        patient, _existing = self.env['res.partner']._mh_register_patient(
            {'name': name, 'mobile': mobile, 'cnic_no': cnic, 'date_of_birth': '1990-01-01'})
        return patient

    def _ui(self, offline=None, partner_id=False):
        type(self).n += 1
        uid = '99071-001-%04d' % self.n
        date = fields.Datetime.to_string(fields.Datetime.now())
        line = {'product_id': self.service.id, 'qty': 1, 'price_unit': 300, 'price_subtotal': 300,
                'price_subtotal_incl': 300, 'discount': 0, 'tax_ids': [[6, 0, []]]}
        data = {'name': 'Order %s' % uid, 'uid': uid, 'sequence_number': self.n,
                'amount_paid': 300, 'amount_total': 300, 'amount_tax': 0, 'amount_return': 0,
                'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
                'partner_id': partner_id, 'user_id': self.env.uid, 'creation_date': date, 'date_order': date,
                'fiscal_position_id': False, 'lines': [[0, 0, line]],
                'statement_ids': [[0, 0, {'name': date, 'payment_method_id': self.cash.id, 'amount': 300}]]}
        if offline:
            data['bn_offline_partner'] = offline
        return {'id': 'mho-%s' % self.n, 'to_invoice': False, 'data': data}

    def _sync(self, *uis):
        result = self.env['pos.order'].create_from_ui(list(uis))
        return result, self.env['pos.order'].browse([r['id'] for r in result])

    # -- kept on the counter -------------------------------------------------

    def test_patients_kept_then_changes_since(self):
        first = self._patient('MHO Ayesha', '3011111111', '42101-1111111-1')
        donor = self.env['res.partner'].create({'name': 'MHO Donor only'})
        Session = self.session
        data = Session.mh_kept_patients()
        ids = [p['id'] for p in data['patients']]
        self.assertIn(first.id, ids)
        self.assertNotIn(donor.id, ids, 'only patients are kept')
        self.assertFalse(data['more'])
        self.assertTrue(data['since'])
        kept = next(p for p in data['patients'] if p['id'] == first.id)
        for field in ('name', 'mobile', 'cnic_no', 'primary_registration_id', 'categories'):
            self.assertIn(field, kept, 'kept as the POS loads its customers')
        # nothing changed since: an empty page
        self.env.cr.execute("UPDATE res_partner SET write_date = %s WHERE id = %s",
                            ['2020-01-01 00:00:00', first.id])
        self.env['res.partner'].invalidate_model(['write_date'])
        since = '2021-01-01 00:00:00'
        self.assertNotIn(first.id, [p['id'] for p in Session.mh_kept_patients(since)['patients']])
        # a patient changed since: in the next page, with the new stamp
        second = self._patient('MHO Bilal', '3022222222', '42101-2222222-2')
        page = Session.mh_kept_patients(since)
        self.assertIn(second.id, [p['id'] for p in page['patients']])
        self.assertGreaterEqual(page['since'], fields.Datetime.to_string(second.write_date))

    def test_kept_patients_only_on_a_medical_counter(self):
        with self.assertRaises(AccessError):
            self.other_session.mh_kept_patients()

    # -- registered offline --------------------------------------------------

    def test_patient_registered_offline_with_its_orders_once(self):
        info = {'ref': 'mho-ref-a', 'kind': 'patient', 'vals': {
            'name': 'MHO Offline Patient', 'mobile': '3033333333', 'cnic_no': '42101-3333333-3',
            'date_of_birth': '1985-05-05'}}
        result, orders = self._sync(self._ui(info, -501), self._ui(info, -501))
        patient = orders[0].partner_id
        self.assertTrue(patient, 'the order has its patient')
        self.assertEqual(orders.partner_id, patient, 'both orders, one patient')
        self.assertEqual(patient.pos_offline_ref, 'mho-ref-a')
        self.assertTrue(patient.filtered_domain(self.env['res.partner']._mh_patient_domain()),
                        'registered as a patient (donee, medical, registered)')
        self.assertEqual(str(patient.date_of_birth), '1985-05-05')
        self.assertEqual(result[0]['bn_offline_partner'], {'ref': 'mho-ref-a', 'id': patient.id})
        # sent again later: the same patient
        _result, later = self._sync(self._ui(info, -501))
        self.assertEqual(later.partner_id, patient)

    def test_offline_patient_already_known_by_cnic(self):
        known = self._patient('MHO Known', '3044444444', '42101-4444444-4')
        info = {'ref': 'mho-ref-b', 'kind': 'patient', 'vals': {
            'name': 'MHO Known Again', 'mobile': '3044444444', 'cnic_no': '42101-4444444-4',
            'date_of_birth': '1990-01-01'}}
        _result, order = self._sync(self._ui(info, -502))
        self.assertEqual(order.partner_id, known, 'the person known by CNIC, no duplicate')

    def test_offline_patient_with_the_mobile_of_a_donor(self):
        """Registered offline with a mobile only: the donor who has it becomes the patient."""
        donor = self.env['res.partner'].create({
            'name': 'MHO Donor', 'mobile': '3066666666',
            'category_id': [(6, 0, self.env.ref('bn_profile_management.donor_partner_category').ids)]})
        info = {'ref': 'mho-ref-e', 'kind': 'patient', 'vals': {
            'name': 'MHO Donor', 'mobile': '3066666666', 'cnic_no': '', 'date_of_birth': '1990-01-01'}}
        _result, order = self._sync(self._ui(info, -505))
        self.assertEqual(order.partner_id, donor)
        self.assertTrue(donor.filtered_domain(self.env['res.partner']._mh_patient_domain()))

    def test_order_kept_when_the_offline_patient_is_refused(self):
        info = {'ref': 'mho-ref-c', 'kind': 'patient', 'vals': {
            'name': 'MHO Bad', 'mobile': '12', 'cnic_no': '1', 'date_of_birth': '1990-01-01'}}
        with mute_logger('odoo.addons.bn_pos_customization.models.pos_order'):
            _result, order = self._sync(self._ui(info, -503))
        self.assertEqual(order.state, 'paid', 'the payment is never lost because of its patient')
        self.assertFalse(order.partner_id)

    def test_offline_donor_still_a_donor(self):
        info = {'ref': 'mho-ref-d', 'vals': {'name': 'MHO Offline Donor', 'donor_type': 'individual',
                                             'mobile': '3055555555', 'country_code_id': self.env.ref('base.pk').id}}
        _result, order = self._sync(self._ui(info, -504))
        self.assertEqual(order.partner_id.name, 'MHO Offline Donor')
        self.assertFalse(order.partner_id.filtered_domain(self.env['res.partner']._mh_patient_domain()))

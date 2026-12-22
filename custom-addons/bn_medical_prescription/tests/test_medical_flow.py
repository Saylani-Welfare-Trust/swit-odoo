# -*- coding: utf-8 -*-
"""One Medical & Health counter: paid till with a doctor, draft prescription filled and
approved on stock by the doctor's side, then billed at the counter."""
from datetime import date

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, TransactionCase, tagged
from odoo.tools.safe_eval import safe_eval


class MedicalCase(TransactionCase):
    """A Medical & Health counter with its doctors, products and a patient."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        Product = env['product.product']
        services = env['product.category'].create({'name': 'MH Services'})
        medicines = env['product.category'].create({'name': 'MH Medicines'})
        pos_medical = env['pos.category'].create({'name': 'MH POS', 'mh_medical': True, 'mh_prescription': True})
        # sold at the counter, but not offered in the prescription lines
        pos_counter_only = env['pos.category'].create({'name': 'MH Counter Only', 'mh_medical': True})
        pos_medicines = env['pos.category'].create({
            'name': 'MH POS Medicines', 'parent_id': pos_medical.id, 'mh_medical': True, 'mh_prescription': True})
        cls.consultation = Product.create({
            'name': 'OPD Consultation', 'detailed_type': 'service', 'available_in_pos': True, 'lst_price': 200,
            'categ_id': services.id})
        cls.other_service = Product.create({
            'name': 'Eye Test', 'detailed_type': 'service', 'available_in_pos': True, 'lst_price': 300,
            'categ_id': services.id})
        cls.medicine = Product.create({
            'name': 'Paracetamol', 'detailed_type': 'product', 'available_in_pos': True, 'lst_price': 50,
            'categ_id': medicines.id, 'pos_categ_ids': [(6, 0, pos_medicines.ids)]})
        cls.counter_only = Product.create({
            'name': 'Counter Only Item', 'detailed_type': 'consu', 'available_in_pos': True,
            'categ_id': services.id, 'pos_categ_ids': [(6, 0, pos_counter_only.ids)]})
        cls.non_medical = Product.create({
            'name': 'Donation Item', 'detailed_type': 'consu', 'available_in_pos': True, 'categ_id': services.id})
        journal = env['account.journal'].create({'name': 'Cash MH', 'code': 'MHC', 'type': 'cash'})
        method = env['pos.payment.method'].create({'name': 'Cash MH', 'journal_id': journal.id})
        plan = env['account.analytic.plan'].create({'name': 'MH Branches'})
        branch = env['account.analytic.account'].create({'name': 'MH Branch', 'plan_id': plan.id})
        cls.counter = env['pos.config'].create({
            'name': 'MH Counter', 'is_medical_pos': True, 'payment_method_ids': [(6, 0, method.ids)],
            'analytic_account_id': branch.id})
        cls.session = env['pos.session'].create({'config_id': cls.counter.id, 'user_id': env.uid})
        cls.location = cls.counter.picking_type_id.default_location_src_id

        # a doctor only has the groups Doctor and Menu: no POS, branch or Allowed Categories
        groups = [env.ref('base.group_user').id, env.ref('bn_medical_pos.group_medical_doctor').id,
                  env.ref('bn_medical_pos.group_medical_menu').id]
        cls.doctor_user = env['res.users'].create({
            'name': 'Doctor User', 'login': 'mh_doctor_user', 'groups_id': [(6, 0, groups)], 'all_nodes': True})
        cls.other_user = env['res.users'].create({
            'name': 'Other User', 'login': 'mh_other_user', 'groups_id': [(6, 0, groups)], 'all_nodes': True})
        cls.doctor = env['medical.doctor'].create({
            'name': 'Dr. A', 'product_ids': [(6, 0, cls.consultation.ids)], 'user_ids': [(6, 0, cls.doctor_user.ids)]})
        cls.other_doctor = env['medical.doctor'].create({
            'name': 'Dr. B', 'product_ids': [(6, 0, cls.other_service.ids)], 'user_ids': [(6, 0, cls.other_user.ids)]})
        cls.patient, _existing = env['res.partner']._mh_register_patient({
            'name': 'Patient One', 'mobile': '03001234567', 'cnic_no': '42101-1234567-1', 'date_of_birth': '1990-01-01'})

    def _order(self, product, doctor=False, prescription=False, amount=200):
        now = str(fields.Datetime.now())
        uid = '00001-%03d-0001' % (self.env['pos.order'].search_count([]) + 1)
        result = self.env['pos.order'].create_from_ui([{'id': uid, 'to_invoice': False, 'data': {
            'name': 'Order %s' % uid, 'uid': uid, 'amount_paid': amount, 'amount_total': amount, 'amount_tax': 0,
            'amount_return': 0, 'pos_session_id': self.session.id, 'pricelist_id': self.counter.pricelist_id.id,
            'partner_id': self.patient.id, 'user_id': self.env.uid, 'sequence_number': 1, 'creation_date': now,
            'date_order': now, 'fiscal_position_id': False, 'to_invoice': False, 'server_id': False,
            'medical_doctor_id': doctor and doctor.id, 'medical_prescription_id': prescription and prescription.id,
            'lines': [[0, 0, {'product_id': product.id, 'qty': 1, 'price_unit': amount, 'discount': 0,
                              'price_subtotal': amount, 'price_subtotal_incl': amount, 'tax_ids': [[6, False, []]],
                              'full_product_name': product.name, 'pack_lot_ids': []}]],
            'statement_ids': [[0, 0, {'payment_method_id': self.counter.payment_method_ids[0].id,
                                      'amount': amount, 'name': now}]],
        }}])
        return self.env['pos.order'].browse(result[0]['id'])

    def _till(self):
        order = self._order(self.consultation, doctor=self.doctor)
        return order, self.env['medical.prescription'].search([('intake_order_id', '=', order.id)])

    def _stock(self, qty):
        self.env['stock.quant']._update_available_quantity(self.medicine, self.location, qty)


@tagged('post_install', '-at_install')
class TestMedicalFlow(MedicalCase):

    def test_doctors_follow_the_selected_products(self):
        doctors = self.session.pos_get_medical_doctors(self.consultation.ids)
        self.assertEqual([doctor['id'] for doctor in doctors], self.doctor.ids)
        self.assertFalse(self.session.pos_get_medical_doctors((self.consultation | self.other_service).ids))

    def test_paid_till_makes_an_empty_draft(self):
        order, prescription = self._till()
        self.assertEqual(len(prescription), 1)
        self.assertEqual(prescription.state, 'draft')
        self.assertEqual(prescription.doctor_id, self.doctor)
        self.assertEqual(prescription.category_product_ids, self.consultation)
        self.assertFalse(prescription.line_ids)
        self.assertEqual(prescription.intake_order_id, order)
        self.assertFalse(prescription.pos_order_id, "the till is not the bill of the prescription")
        self.assertEqual(self.session.pos_get_till_prescription(order.id), prescription.name)
        self.assertFalse(self.session.pos_get_medical_prescriptions(self.patient.id, ''))

    def test_approval_needs_stock(self):
        self.env.company.stop_negative_stock = True
        _order, prescription = self._till()
        prescription = prescription.with_user(self.doctor_user)
        self.assertEqual(prescription.category_name, 'OPD Consultation', "shown outside the user's product categories")
        with self.assertRaises(UserError):
            prescription.action_approve()  # no product yet
        prescription.write({'line_ids': [(0, 0, {'product_id': self.medicine.id, 'qty': 2, 'price_unit': 1})]})
        self.assertEqual(prescription.line_ids.price_unit, 50, "a user adds products at their sales price")
        with self.assertRaises(UserError):
            prescription.action_approve()  # on hand 0
        self.assertEqual(prescription.state, 'draft')
        self._stock(-3)
        with self.assertRaises(UserError):
            prescription.action_approve()  # negative on hand
        self._stock(5)
        prescription.action_approve()
        self.assertEqual(prescription.state, 'approved')
        self.assertEqual(prescription.approved_by_id, self.doctor_user)
        self.assertEqual(len(self.session.pos_get_medical_prescriptions(self.patient.id, '')), 1)
        with self.assertRaises(UserError):
            prescription.line_ids.qty = 9  # approved: locked

    def test_prescriptions_follow_the_doctor(self):
        _order, prescription = self._till()
        Prescription = self.env['medical.prescription']
        self.assertIn(prescription, Prescription.with_user(self.doctor_user).search([]))
        self.assertNotIn(prescription, Prescription.with_user(self.other_user).search([]))
        with self.assertRaises(AccessError):
            prescription.with_user(self.other_user).action_approve()
        with self.assertRaises(AccessError):
            prescription.with_user(self.doctor_user).write({'state': 'approved'})
        with self.assertRaises(AccessError):
            prescription.with_user(self.doctor_user).write({'doctor_id': self.other_doctor.id})

    def _refer(self, prescription, user, doctor, category=False, request=False):
        """The Refer popup, as the user fills it"""
        wizard = Form(self.env['medical.prescription.refer'].with_user(user).with_context(
            default_prescription_id=prescription.id))
        wizard.doctor_id = doctor
        if category:
            wizard.category_id = category
        if request:
            wizard.request = request
        return wizard.save().action_refer()

    def _return(self, prescription, user, remarks):
        """The Return popup, as the user fills it"""
        wizard = Form(self.env['medical.prescription.return'].with_user(user).with_context(
            default_prescription_id=prescription.id))
        wizard.remarks = remarks
        action = wizard.save().action_return()
        self.env.invalidate_all()
        return action

    def _approved(self, note=False, doctor=None):
        """A prescription of the medicine for the patient, approved"""
        prescription = self.env['medical.prescription'].create({
            'partner_id': self.patient.id, 'doctor_id': (doctor or self.doctor).id, 'note': note,
            'location_id': self.location.id,
            'line_ids': [(0, 0, {'product_id': self.medicine.id, 'qty': 2, 'price_unit': 50, 'note': '1 x 3 daily'})]})
        self._stock(5)
        prescription.action_approve()
        return prescription

    def _previous(self, prescription, user):
        prescription.invalidate_recordset(['previous_prescriptions'])
        return prescription.with_user(user).read(['previous_prescriptions'])[0]['previous_prescriptions'] or ''

    def test_referral_to_another_doctor(self):
        _order, prescription = self._till()
        Prescription = self.env['medical.prescription']
        as_doctor = prescription.with_user(self.doctor_user)
        as_doctor.write({'line_ids': [(0, 0, {'product_id': self.medicine.id, 'qty': 1})]})
        prescription.message_subscribe(partner_ids=(self.doctor_user | self.other_user).partner_id.ids)
        action = self._refer(prescription, self.doctor_user, self.other_doctor)
        self.assertEqual(action['params']['next']['res_model'], 'medical.prescription')
        self.assertEqual(action['params']['next']['target'], 'main', "the list: the user can't read the form again")
        # the prescription is the other doctor's; their only product is the Category without choosing it
        self.assertEqual(prescription.doctor_id, self.other_doctor)
        self.assertEqual(prescription.referred_by_id, self.doctor)
        self.assertEqual(prescription.category_product_ids, self.other_service)
        self.assertEqual(prescription.category_name, self.other_service.display_name)
        self.assertIn(prescription, Prescription.with_user(self.other_user).search([]))
        prescription.with_user(self.other_user).write({'note': 'Seen by Dr. B'})
        # the referring doctor no longer sees it, nor its lines, nor its messages
        self.env.invalidate_all()
        self.assertNotIn(prescription, Prescription.with_user(self.doctor_user).search([]))
        self.assertFalse(self.env['medical.prescription.line'].with_user(self.doctor_user).search(
            [('prescription_id', '=', prescription.id)]))
        with self.assertRaises(AccessError):
            as_doctor.read(['name'])
        with self.assertRaises(AccessError):
            as_doctor.write({'note': 'Changed by Dr. A'})
        with self.assertRaises(AccessError):
            as_doctor.action_approve()
        self.assertNotIn(self.doctor_user.partner_id, prescription.message_partner_ids)
        self.assertIn(self.other_user.partner_id, prescription.message_partner_ids)
        # Referred By is set by the referral only
        for field in ('referred_by_id', 'referrer_ids'):
            with self.assertRaises(AccessError):
                prescription.with_user(self.other_user).write({field: False})

    def test_referral_chooses_the_category_of_the_doctor(self):
        """A doctor listed on several products: the user chooses one, whatever products the user can read"""
        second = self.env['product.product'].create({
            'name': 'Eye Operation', 'detailed_type': 'service', 'available_in_pos': True,
            'categ_id': self.other_service.categ_id.id})
        self.other_doctor.product_ids = [(4, second.id)]
        _order, prescription = self._till()
        Refer = self.env['medical.prescription.refer'].with_user(self.doctor_user)
        with self.assertRaises(AssertionError):  # required, not chosen for the user
            self._refer(prescription, self.doctor_user, self.other_doctor)
        self.assertEqual(prescription.doctor_id, self.doctor)
        # not one of the doctor's
        with self.assertRaises(UserError):
            Refer.create({'prescription_id': prescription.id, 'doctor_id': self.other_doctor.id,
                          'category_id': self.consultation.id}).action_refer()
        # the dropdown: only the doctor's products, also the ones the user has no access to
        Product = self.env['product.product'].with_user(self.doctor_user)
        self.assertNotIn(second, Product.search([]))
        offered = Product.with_context(medical_refer_doctor_id=self.other_doctor.id).name_search('', [], 'ilike', 8)
        self.assertEqual({product_id for product_id, _name in offered}, set((self.other_service | second).ids))
        self.assertNotIn(second.id, [product_id for product_id, _name in Product.name_search('Eye')])
        self._refer(prescription, self.doctor_user, self.other_doctor, second)
        self.assertEqual(prescription.category_product_ids, second)
        self.assertEqual(prescription.category_name, 'Eye Operation')

    def test_referral_needs_draft_and_a_doctor_category(self):
        _order, prescription = self._till()
        Refer = self.env['medical.prescription.refer']
        no_products = self.env['medical.doctor'].create({'name': 'Dr. C', 'user_ids': [(6, 0, self.other_user.ids)]})
        with self.assertRaises(UserError):
            prescription.with_user(self.doctor_user)._refer_to(no_products, no_products.product_ids)
        self.assertEqual(prescription.doctor_id, self.doctor)
        # only the prescriptions of the user's doctors
        with self.assertRaises(AccessError):
            Refer.with_user(self.other_user).create({
                'prescription_id': prescription.id, 'doctor_id': self.other_doctor.id,
                'category_id': self.other_service.id}).action_refer()
        as_doctor = prescription.with_user(self.doctor_user)
        as_doctor.write({'line_ids': [(0, 0, {'product_id': self.medicine.id, 'qty': 1})]})
        self._stock(1)
        as_doctor.action_approve()
        with self.assertRaises(UserError):
            self._refer(prescription, self.doctor_user, self.other_doctor)

    def test_referral_returned_with_remarks(self):
        """Dr. A sends the patient to Dr. B for a test, Dr. B returns it with the findings, Dr. A prescribes"""
        _order, prescription = self._till()
        Prescription = self.env['medical.prescription']
        Referral = self.env['medical.prescription.referral']
        as_a, as_b = prescription.with_user(self.doctor_user), prescription.with_user(self.other_user)
        self.assertFalse(prescription.referral_state)
        self._refer(prescription, self.doctor_user, self.other_doctor, request='X-Ray of the left knee')
        self.assertEqual(prescription.referral_state, 'referred')
        self.env.invalidate_all()
        # Dr. B reads what is asked for; Dr. A sees neither the prescription nor its referral
        self.assertEqual(as_b.referral_ids.request, 'X-Ray of the left knee')
        self.assertFalse(Referral.with_user(self.doctor_user).search([('prescription_id', '=', prescription.id)]))
        report = self.env['ir.attachment'].with_user(self.other_user).create({
            'name': 'xray.txt', 'raw': b'report', 'res_model': 'medical.prescription', 'res_id': prescription.id})
        with self.assertRaises(AccessError):
            report.with_user(self.doctor_user).read(['name'])
        # remarks are needed, and Dr. A can't return it for them
        with self.assertRaises(AssertionError):
            self._return(prescription, self.other_user, False)
        with self.assertRaises(UserError):
            as_b._return_to_referrer('  ')
        with self.assertRaises(AccessError):
            as_a._return_to_referrer('Mine again')
        prescription.message_subscribe(partner_ids=self.other_user.partner_id.ids)
        action = self._return(prescription, self.other_user, 'Hairline fracture')
        self.assertEqual(action['params']['next']['target'], 'main')
        # Dr. A's again, with its category, the remarks and the report
        self.assertEqual(prescription.doctor_id, self.doctor)
        self.assertEqual(prescription.category_product_ids, self.consultation)
        self.assertEqual(prescription.referral_state, 'returned')
        self.assertFalse(prescription.referred_by_id | prescription.referrer_ids)
        self.assertIn(prescription, Prescription.with_user(self.doctor_user).search([]))
        self.assertEqual(as_a.referral_ids.remarks, 'Hairline fracture')
        self.assertEqual(as_a.referral_ids.returned_by_id, self.other_user)
        self.assertEqual(report.with_user(self.doctor_user).name, 'xray.txt')
        # no longer Dr. B's
        self.assertNotIn(prescription, Prescription.with_user(self.other_user).search([]))
        self.assertFalse(Referral.with_user(self.other_user).search([('prescription_id', '=', prescription.id)]))
        self.assertNotIn(self.other_user.partner_id, prescription.message_partner_ids)
        # nothing left to return; it can be referred again, or prescribed
        with self.assertRaises(UserError):
            as_a._return_to_referrer('Again')
        self._refer(prescription, self.doctor_user, self.other_doctor)
        self.assertEqual(prescription.referral_state, 'referred')
        self._return(prescription, self.other_user, 'Healed')
        self.assertEqual(sorted(as_a.referral_ids.mapped('remarks')), ['Hairline fracture', 'Healed'])
        as_a.write({'line_ids': [(0, 0, {'product_id': self.medicine.id, 'qty': 1})]})
        self._stock(1)
        as_a.action_approve()
        self.assertEqual(prescription.state, 'approved')
        # shown to Dr. A at the next visit: it isn't a referred one anymore
        _order, next_visit = self._till()
        self.assertIn(prescription.name, self._previous(next_visit, self.doctor_user))
        # the referrals are written by the popups only
        for user in (self.doctor_user, self.other_user):
            self.assertFalse(Referral.with_user(user).check_access_rights('create', False))
            self.assertFalse(Referral.with_user(user).check_access_rights('write', False))

    def test_referral_returned_one_doctor_at_a_time(self):
        """Dr. A > Dr. B > Dr. C: Dr. C returns it to Dr. B, who returns it to Dr. A"""
        third_user = self.other_user.copy({'login': 'mh_third_user'})
        third = self.env['medical.doctor'].create({
            'name': 'Dr. C', 'product_ids': [(6, 0, self.consultation.ids)], 'user_ids': [(6, 0, third_user.ids)]})
        _order, prescription = self._till()
        self._refer(prescription, self.doctor_user, self.other_doctor)
        # Dr. B doesn't refer it to who referred it: it is returned
        with self.assertRaises(UserError):
            prescription.with_user(self.other_user)._refer_to(self.doctor, self.consultation)
        self._refer(prescription, self.other_user, third)
        self._return(prescription, third_user, 'From C')
        self.assertEqual(prescription.doctor_id, self.other_doctor)
        self.assertEqual(prescription.category_product_ids, self.other_service)
        self.assertEqual(prescription.referred_by_id, self.doctor)
        self.assertEqual(prescription.referrer_ids, self.doctor)
        self.assertEqual(prescription.referral_state, 'referred', "still to be returned to Dr. A")
        self._return(prescription, self.other_user, 'From B')
        self.assertEqual(prescription.doctor_id, self.doctor)
        self.assertEqual(prescription.category_product_ids, self.consultation)
        self.assertEqual(prescription.referral_state, 'returned')
        self.assertEqual({r.from_doctor_id.name: r.remarks for r in prescription.referral_ids},
                         {'Dr. A': 'From B', 'Dr. B': 'From C'})

    def test_previous_prescriptions_of_the_patient(self):
        _order, first_visit = self._till()
        self.assertFalse(self._previous(first_visit, self.doctor_user), "nothing before, nothing shown")
        mine = self._approved(note='Rest for a week')
        others = self._approved(doctor=self.other_doctor)
        cancelled = self._approved()
        cancelled.action_cancel()
        draft = self.env['medical.prescription'].create({'partner_id': self.patient.id, 'doctor_id': self.doctor.id})
        stranger = self.env['res.partner']._mh_register_patient({
            'name': 'Patient Two', 'mobile': '03007654399', 'cnic_no': '42101-7654399-1', 'date_of_birth': '1990-01-01'})[0]
        not_theirs = self._approved()
        not_theirs.partner_id = stranger
        shown = self._previous(first_visit, self.doctor_user)
        for text in (mine.name, 'Rest for a week', 'Paracetamol', '1 x 3 daily', others.name, 'Dr. B'):
            self.assertIn(text, shown)
        for prescription in (first_visit, cancelled, draft, not_theirs):
            self.assertNotIn(prescription.name, shown)
        self.assertNotIn('50', shown.replace(mine.name, '').replace(others.name, ''), "no prices")
        # still no access to the other doctor's prescription itself
        with self.assertRaises(AccessError):
            others.with_user(self.doctor_user).read(['name'])
        # an approved prescription lists those approved before it only
        mine.approved_date = '2026-01-01 10:00:00'
        others.approved_date = '2026-01-02 10:00:00'
        self.assertFalse(self._previous(mine, self.doctor_user))
        self.assertIn(mine.name, self._previous(others, self.other_user))
        # shown as soon as the patient is chosen
        manager = self.env['res.users'].create({
            'name': 'MH Admin', 'login': 'mh_admin_history', 'all_nodes': True,
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref('bn_medical_pos.group_medical_manager').id])]})
        form = Form(self.env['medical.prescription'].with_user(manager))
        self.assertFalse(form.previous_count)
        form.partner_id = self.patient
        self.assertEqual(form.previous_count, 2)
        # a user without a Medical & Health group gets nothing
        plain = self.env['res.users'].create({
            'name': 'Plain', 'login': 'mh_plain', 'groups_id': [(6, 0, self.env.ref('base.group_user').ids)]})
        self.assertFalse(self.env['medical.prescription'].with_user(plain).new({'partner_id': self.patient.id}).previous_prescriptions)

    def test_referred_prescription_is_hidden_from_the_previous_ones(self):
        """Also after a second referral: Dr. A referred it to Dr. B, who referred it to Dr. C"""
        third_user = self.other_user.copy({'login': 'mh_third_user'})
        third = self.env['medical.doctor'].create({
            'name': 'Dr. C', 'product_ids': [(6, 0, self.consultation.ids)], 'user_ids': [(6, 0, third_user.ids)]})
        _order, referred = self._till()
        self._refer(referred, self.doctor_user, self.other_doctor)
        self._refer(referred, self.other_user, third)
        self.assertEqual(referred.referred_by_id, self.other_doctor)
        self.assertEqual(referred.referrer_ids, self.doctor | self.other_doctor)
        referred.write({'line_ids': [(0, 0, {'product_id': self.medicine.id, 'qty': 1})]})
        self._stock(1)
        referred.action_approve()
        _order, next_visit = self._till()
        shown = self._previous(next_visit, self.doctor_user)
        self.assertNotIn(referred.name, shown)
        self.assertNotIn('Paracetamol', shown)
        self.assertIn('not shown to you', shown)
        next_visit.sudo().doctor_id = third
        self.assertIn(referred.name, self._previous(next_visit, third_user))
        # referred back to a doctor of the user: theirs again
        referred.sudo().doctor_id = self.doctor
        next_visit.sudo().doctor_id = self.doctor
        self.assertIn(referred.name, self._previous(next_visit, self.doctor_user))

    def test_doctor_with_only_doctor_and_menu_groups(self):
        _order, prescription = self._till()
        self.assertTrue(prescription.pos_analytic_account_id, "made at a branch the doctor isn't scoped on")
        as_doctor = prescription.with_user(self.doctor_user)
        self.assertEqual(self.env['medical.prescription'].with_user(self.doctor_user).search([]), prescription)
        self.assertTrue(as_doctor.has_till)
        Product = self.env['product.product'].with_user(self.doctor_user)
        self.assertIn(self.medicine, Product.search([]), "products of the categories switched on")
        self.assertNotIn(self.non_medical, Product.search([]))
        for model in ('pos.order', 'pos.session'):
            self.assertFalse(self.env[model].with_user(self.doctor_user).check_access_rights('read', False))
        with self.assertRaises(AccessError):
            self.env['medical.prescription'].with_user(self.doctor_user).create({'partner_id': self.patient.id})
        as_doctor.write({'line_ids': [(0, 0, {'product_id': self.medicine.id, 'qty': 1})]})
        self._stock(1)
        as_doctor.action_approve()
        self.assertEqual(prescription.state, 'approved')

    def test_doctor_stays_limited_with_settings_rights(self):
        _order, mine = self._till()
        others = self.env['medical.prescription'].create({'partner_id': self.patient.id, 'doctor_id': self.other_doctor.id})
        no_doctor = self.env['medical.prescription'].create({'partner_id': self.patient.id})
        everything = mine | others | no_doctor
        Prescription = self.env['medical.prescription']
        settings = self.env.ref('base.group_system')
        self.doctor_user.groups_id = [(4, settings.id)]
        self.assertEqual(Prescription.with_user(self.doctor_user).search([('id', 'in', everything.ids)]), mine)
        # Settings with a Medical group but not Doctor, and Medical Administrators, keep seeing everything
        admin = self.env['res.users'].create({
            'name': 'Settings User', 'login': 'mh_settings_user', 'all_nodes': True,
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id, settings.id,
                                  self.env.ref('bn_medical_pos.group_medical_user').id])]})
        self.assertEqual(Prescription.with_user(admin).search([('id', 'in', everything.ids)]), everything)
        self.doctor_user.groups_id = [(4, self.env.ref('bn_medical_pos.group_medical_manager').id)]
        self.assertEqual(Prescription.with_user(self.doctor_user).search([('id', 'in', everything.ids)]), everything)

    def test_product_line_follows_the_pos_categories(self):
        _order, prescription = self._till()
        domain = safe_eval(self.env['medical.prescription.line']._fields['product_id'].domain)
        offered = self.env['product.product'].search(domain)
        self.assertIn(self.medicine, offered, "Prescription is switched on for its category")
        self.assertNotIn(self.non_medical, offered)
        self.assertNotIn(self.counter_only, offered, "Medical & Health without Prescription: counter only")
        # a doctor has no POS rights: the dropdown still has to work for them
        self.assertEqual(self.env['product.product'].with_user(self.doctor_user).search(domain) & self.medicine, self.medicine)
        for product in (self.non_medical, self.counter_only):
            with self.assertRaises(ValidationError):
                prescription.write({'line_ids': [(0, 0, {'product_id': product.id, 'qty': 1})]})
        self.assertFalse(prescription.line_ids)

    def test_number_restarts_every_day(self):
        _order, prescription = self._till()
        today = fields.Date.context_today(prescription).strftime('%d%m%Y')
        self.assertRegex(prescription.name, r'^RX/%s/\d{4}$' % today)
        Sequence = self.env['ir.sequence']
        later = date(2099, 1, 1)
        self.assertEqual(Sequence.next_by_code('medical.prescription', sequence_date=later), 'RX/01012099/0001')
        self.assertEqual(Sequence.next_by_code('medical.prescription', sequence_date=later), 'RX/01012099/0002')
        self.assertEqual(Sequence.next_by_code('medical.prescription', sequence_date=date(2099, 1, 2)), 'RX/02012099/0001')

    def test_on_hand_shown_and_prices_hidden(self):
        _order, prescription = self._till()
        self._stock(7)
        prescription.write({'line_ids': [(0, 0, {'product_id': self.medicine.id, 'qty': 1})]})
        line = prescription.with_user(self.doctor_user).line_ids
        self.assertTrue(line.is_storable)
        self.assertEqual(line.qty_on_hand, 7)
        view = self.env.ref('bn_medical_prescription.medical_prescription_view_form')
        doctor_arch = self.env['medical.prescription'].with_user(self.doctor_user).get_view(view.id)['arch']
        self.assertIn('qty_on_hand', doctor_arch)
        for price in ('price_unit', 'price_subtotal', 'amount_total'):
            self.assertNotIn('name="%s"' % price, doctor_arch)
        manager = self.env['res.users'].create({
            'name': 'MH Admin', 'login': 'mh_admin_view',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref('bn_medical_pos.group_medical_manager').id])]})
        self.assertIn('name="price_unit"', self.env['medical.prescription'].with_user(manager).get_view(view.id)['arch'])

    def test_approval_needs_stock_without_stop_negative_stock(self):
        """Stop Negative Stock off lets the stock go below zero elsewhere, not a prescription."""
        self.env.company.stop_negative_stock = False
        _order, prescription = self._till()
        service = self.env['product.product'].create({
            'name': 'Dressing', 'detailed_type': 'service', 'available_in_pos': True,
            'pos_categ_ids': [(6, 0, self.medicine.pos_categ_ids.ids)]})
        prescription.write({'line_ids': [(0, 0, {'product_id': product.id, 'qty': 2, 'price_unit': 50})
                                         for product in (self.medicine, service)]})
        for on_hand in (0, -3):
            if on_hand:
                self._stock(on_hand)
            with self.assertRaises(UserError) as refused:
                prescription.with_user(self.doctor_user).action_approve()
            self.assertIn('Paracetamol', str(refused.exception))
            self.assertNotIn('Dressing', str(refused.exception), "a service has no stock")
            self.assertEqual(prescription.state, 'draft')
        self._stock(4)  # -3 + 4 = 1
        prescription.with_user(self.doctor_user).action_approve()
        self.assertEqual(prescription.state, 'approved')

    def test_buttons_of_the_previous_prescriptions_and_referrals(self):
        _order, prescription = self._till()
        as_doctor = prescription.with_user(self.doctor_user)
        self.assertEqual((as_doctor.previous_count, as_doctor.referral_count), (0, 0), "no button")
        mine, others = self._approved(), self._approved(doctor=self.other_doctor)
        self._refer(prescription, self.doctor_user, self.other_doctor)
        self._return(prescription, self.other_user, 'Healed')
        self.assertEqual((as_doctor.previous_count, as_doctor.referral_count), (2, 1))
        # a doctor can't open the other doctors' prescriptions: a popup with the summary
        for action, field in ((as_doctor.action_open_previous(), 'previous_prescriptions'),
                              (as_doctor.action_open_referrals(), 'referral_ids')):
            self.assertEqual((action['res_id'], action['target']), (prescription.id, 'new'))
            self.assertIn('name="%s"' % field, as_doctor.get_view(action['views'][0][0], 'form')['arch'])
        # on the buttons only, not on the form
        arch = as_doctor.get_view(self.env.ref('bn_medical_prescription.medical_prescription_view_form').id)['arch']
        for field in ('previous_prescriptions', 'referral_ids'):
            self.assertNotIn('name="%s"' % field, arch)
        # an administrator opens the list
        manager = self.env['res.users'].create({
            'name': 'MH Admin', 'login': 'mh_admin_buttons', 'all_nodes': True,
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref('bn_medical_pos.group_medical_manager').id])]})
        action = prescription.with_user(manager).action_open_previous()
        self.assertEqual(self.env['medical.prescription'].with_user(manager).search(action['domain']), mine | others)

    def test_doctor_chooses_the_location(self):
        self.env.company.stop_negative_stock = True
        _order, prescription = self._till()
        self.assertEqual(prescription.location_id, self.location, "the counter's stock location by default")
        shelf = self.env['stock.location'].create({'name': 'MH Shelf', 'usage': 'internal', 'location_id': self.location.location_id.id})
        self.assertIn(shelf, self.env['stock.location'].with_user(self.doctor_user).search([('usage', '=', 'internal')]))
        as_doctor = prescription.with_user(self.doctor_user)
        as_doctor.write({'location_id': shelf.id, 'line_ids': [(0, 0, {'product_id': self.medicine.id, 'qty': 1})]})
        self._stock(5)  # at the counter's location, not on the shelf
        self.assertEqual(as_doctor.line_ids.qty_on_hand, 0)
        with self.assertRaises(UserError):
            as_doctor.action_approve()
        self.env['stock.quant']._update_available_quantity(self.medicine, shelf, 2)
        as_doctor.invalidate_recordset()
        self.assertEqual(as_doctor.line_ids.qty_on_hand, 2)
        as_doctor.action_approve()
        self.assertEqual(prescription.state, 'approved')

    def test_bill_of_the_approved_prescription(self):
        _order, prescription = self._till()
        prescription.write({'line_ids': [(0, 0, {'product_id': self.medicine.id, 'qty': 1, 'price_unit': 50})]})
        self._stock(1)
        prescription.action_approve()
        self.assertTrue(self.session.pos_check_medical_prescription(prescription.id, self.patient.id))
        bill = self._order(self.medicine, prescription=prescription, amount=50)
        self.assertEqual(prescription.state, 'billed')
        self.assertEqual(prescription.pos_order_id, bill)
        self.assertFalse(bill.medical_doctor_id, "a bill doesn't make another prescription")
        self.assertEqual(self.env['medical.prescription'].search_count([('intake_order_id', '=', bill.id)]), 0)
        with self.assertRaises(UserError):
            self.session.pos_check_medical_prescription(prescription.id, self.patient.id)

    def test_bill_delivers_from_the_prescription_location(self):
        """The bill's goods leave at once from the prescription's location, validated and valued, as a
        delivery of the bill (the closing of the session books its cost); the POS moves no stock for them."""
        shelf = self.env['stock.location'].create({
            'name': 'MH Shelf', 'usage': 'internal', 'location_id': self.location.location_id.id})
        self.medicine.standard_price = 30
        _order, prescription = self._till()
        prescription.write({'location_id': shelf.id, 'line_ids': [(0, 0, {'product_id': self.medicine.id, 'qty': 1})]})
        self.env['stock.quant']._update_available_quantity(self.medicine, shelf, 5)
        prescription.action_approve()
        bill = self._order(self.medicine, prescription=prescription, amount=50)

        delivery = prescription.picking_ids
        self.assertEqual(len(delivery), 1)
        self.assertEqual(delivery.state, 'done')
        self.assertEqual(delivery.location_id, shelf)
        self.assertEqual(delivery.location_dest_id.usage, 'customer')
        self.assertEqual(delivery.partner_id, self.patient)
        self.assertEqual((delivery.pos_order_id, delivery.pos_session_id), (bill, self.session))
        self.assertIn(delivery, bill.picking_ids)
        self.assertEqual(delivery.move_ids.quantity, 1)
        self.assertAlmostEqual(sum(delivery.move_ids.stock_valuation_layer_ids.mapped('value')), -30)
        self.assertEqual(prescription.delivery_count, 1)
        self.assertEqual(prescription.action_open_deliveries()['res_id'], delivery.id)

        # once: the order synced again, the session closed
        bill._create_order_picking()
        self.session._create_picking_at_end_of_session()
        moves = self.env['stock.move'].search([('product_id', '=', self.medicine.id)])
        self.assertEqual(moves.picking_id, delivery)
        self.assertEqual(self.medicine.with_context(location=shelf.id).qty_available, 4)
        self.assertEqual(self.medicine.with_context(location=self.location.id).qty_available, 0)

    def test_bill_needs_stock_at_the_prescription_location(self):
        """Stop Negative Stock: the bill comes in only while its goods are still at the prescription's location."""
        self.env.company.stop_negative_stock = True
        prescription = self._approved()
        self._stock(-5)
        with self.assertRaises(UserError):
            self._order(self.medicine, prescription=prescription, amount=50)
        self.assertEqual(prescription.state, 'approved')
        self._stock(1)
        self._order(self.medicine, prescription=prescription, amount=50)
        self.assertEqual(prescription.state, 'billed')
        self.assertEqual(prescription.picking_ids.state, 'done')


class TestMedicalPatientIsOneContact(MedicalCase):

    def test_donor_with_the_same_mobile_becomes_the_patient(self):
        """A donor created at the till (mobile, no CNIC) who comes as a patient
        keeps one contact: it gets the patient tags and the CNIC."""
        Partner = self.env['res.partner']
        donor_tag = self.env.ref('bn_profile_management.donor_partner_category')
        donor = Partner.create({'name': 'Walk-in Donor', 'mobile': '3007654321',
                                'category_id': [(6, 0, donor_tag.ids)]})
        count = Partner.search_count([])
        patient, existing = Partner._mh_register_patient({
            'name': 'Walk-in Donor', 'mobile': '0300-7654321', 'cnic_no': '42101-7654321-1',
            'date_of_birth': '1985-05-05'})
        self.assertTrue(existing)
        self.assertEqual(patient, donor)
        self.assertEqual(Partner.search_count([]), count, 'no second contact')
        self.assertEqual(donor.cnic_no, '42101-7654321-1')
        self.assertIn(donor_tag, donor.category_id, 'still a donor')
        self.assertIn(self.env.ref('bn_profile_management.donee_partner_category'), donor.category_id)

    def test_same_mobile_with_another_cnic_is_refused(self):
        """Another person's mobile (different CNIC) is not taken over."""
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.env['res.partner']._mh_register_patient({
                'name': 'Someone Else', 'mobile': '03001234567', 'cnic_no': '42101-9999999-9',
                'date_of_birth': '1990-01-01'})

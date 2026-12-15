"""Medical & Health counter, also offline: the counter keeps the approved
prescriptions waiting for their bill and the doctors with their products;
a prescription billed twice (two counters offline) keeps both orders and
says so on its chatter."""
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .test_medical_flow import MedicalCase


@tagged('post_install', '-at_install')
class TestMedicalPosOffline(MedicalCase):

    def _approved(self):
        _order, prescription = self._till()
        prescription.write({'line_ids': [(0, 0, {'product_id': self.medicine.id, 'qty': 1, 'price_unit': 50})]})
        self._stock(1)
        prescription.action_approve()
        return prescription

    def _notes(self, record):
        record.invalidate_recordset(['message_ids'])
        return ' '.join(str(body) for body in record.message_ids.mapped('body'))

    def test_kept_prescriptions_and_doctors(self):
        prescription = self._approved()
        _order, draft = self._till()
        data = self.session.pos_medical_offline_data()
        kept = {p['id']: p for p in data['prescriptions']}
        self.assertIn(prescription.id, kept)
        self.assertNotIn(draft.id, kept, "only approved prescriptions wait for their bill")
        entry = kept[prescription.id]
        self.assertEqual(entry['partner']['id'], self.patient.id)
        self.assertEqual([(l['product_id'], l['qty'], l['price_unit']) for l in entry['lines']],
                         [(self.medicine.id, 1.0, 50.0)])
        doctors = {d['id']: d for d in data['doctors']}
        self.assertEqual(doctors[self.doctor.id]['product_ids'], self.consultation.ids)
        self.assertEqual(doctors[self.other_doctor.id]['product_ids'], self.other_service.ids)

    def test_billed_prescription_no_longer_kept(self):
        prescription = self._approved()
        self._order(self.medicine, prescription=prescription, amount=50)
        kept = [p['id'] for p in self.session.pos_medical_offline_data()['prescriptions']]
        self.assertNotIn(prescription.id, kept)

    def test_only_on_a_medical_counter(self):
        journal = self.env['account.journal'].create({'name': 'Cash Not MH', 'code': 'NMH', 'type': 'cash'})
        method = self.env['pos.payment.method'].create({'name': 'Cash Not MH', 'journal_id': journal.id})
        config = self.env['pos.config'].create({'name': 'Not MH', 'payment_method_ids': [(6, 0, method.ids)]})
        session = self.env['pos.session'].create({'config_id': config.id, 'user_id': self.env.uid})
        with self.assertRaises(AccessError):
            session.pos_medical_offline_data()

    def test_billed_twice_keeps_both_orders_with_a_note(self):
        """Two counters billed the same prescription offline: the second order
        is kept (an error would leave it stuck on its POS) and noted."""
        prescription = self._approved()
        first = self._order(self.medicine, prescription=prescription, amount=50)
        second = self._order(self.medicine, prescription=prescription, amount=50)
        self.assertEqual(second.state, 'paid')
        self.assertEqual(second.medical_prescription_id, prescription)
        self.assertEqual(prescription.state, 'billed')
        self.assertEqual(prescription.pos_order_id, first)
        notes = self._notes(prescription)
        self.assertIn('Billed again on %s' % second.name, notes)
        self.assertIn(first.name, notes)
        self.assertIn('refund', notes)

    def test_same_order_synced_again_gives_no_note(self):
        prescription = self._approved()
        bill = self._order(self.medicine, prescription=prescription, amount=50)
        prescription._mark_billed(bill)
        self.assertNotIn('Billed again', self._notes(prescription))

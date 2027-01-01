# -*- coding: utf-8 -*-
import datetime

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .test_profile_management import ProfileCase


@tagged('post_install', '-at_install')
class TestAutoRegister(ProfileCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.umair = cls.env['res.users'].create({'name': 'Test Umair (99153)', 'login': 'test_umair'})
        cls.coded = cls.env['res.users'].create({'name': 'Test Coded', 'login': '99154'})

    def _created_by(self, user, name, **vals):
        partner = self._donee(name, **vals)
        self.env.flush_all()
        self.env.cr.execute('UPDATE res_partner SET create_uid = %s WHERE id = %s', (user.id, partner.id))
        partner.invalidate_recordset()
        return partner

    def _run(self, *names):
        return self.Partner._cron_register_draft_donees(list(names))

    def test_users_matched(self):
        match = self.Partner._auto_register_users
        self.assertEqual(match(['test umair(99153)']), self.umair)
        self.assertEqual(match(['TEST_UMAIR']), self.umair)
        self.assertEqual(match(['Somebody(99154)']), self.coded)
        self.assertFalse(match(['Test Nobody', '', 'Umair']))
        self.umair.copy({'name': 'Test Umair(99153)', 'login': 'test_umair_2'})
        self.assertFalse(match(['Test Umair(99153)']), 'ambiguous')

    def test_similar_names_matched(self):
        match = self.Partner._auto_register_users
        new = lambda name, login: self.env['res.users'].create({
            'name': name, 'login': login, 'groups_id': [(6, 0, self.env.ref('base.group_user').ids)]})
        zaif = new('Zaif ur Rahmanov', 'sim_1')
        self.assertEqual(match(['Zaif ur rehmanov']), zaif)
        self.assertFalse(match(['Zaif ur rehmanov Khan Sahib']), 'another name')
        qamar = new('Qamar Parvez (99201)', 'sim_2')
        self.assertEqual(match(['Qamar Parvaiz(99201)']), qamar)
        self.assertEqual(match(['Qamar Parvaiz']), qamar)
        self.assertFalse(match(['Qamar Parvaiz(99999)']), 'another code is another person')
        other = new('Qamar Parveiz', 'sim_3')
        self.assertEqual(match(['Qamar Parvaiz(99201)']), qamar, 'the same code first')
        self.assertFalse(match(['Qamar Parvaiz']), 'several similar users')
        self.assertEqual(match(['qamar parveiz']), other, 'the exact name first')

    def test_missing_required_fields_bypassed(self):
        self.individual.registration_required_field_ids = self.env['ir.model.fields']._get('res.partner', 'city')
        self.donee.registration_pattern = '{YY}-{BY}-{SEQ}-{CHECK}'
        empty = self._created_by(self.umair, 'Empty', date_of_birth=False, gender=False)
        other = self._created_by(self.coded, 'Other user', date_of_birth=False)
        rejected = self._created_by(self.umair, 'Rejected')
        rejected.action_reject()
        donor = self._created_by(self.umair, 'Donor', category_id=[(6, 0, self.donor.ids)])
        with self.assertRaises(ValidationError):
            empty.action_register()
        self.assertEqual(self._run('Test Umair(99153)'), empty)
        self.assertEqual(empty.state, 'register')
        self.assertTrue(empty.primary_registration_id)
        self.assertEqual((other.state, rejected.state, donor.state), ('draft', 'reject', 'draft'))
        # only the scheduled action bypasses
        with self.assertRaises(ValidationError):
            other.action_register()

    def test_change_request_registered_again(self):
        donee = self._created_by(self.umair, 'Changed')
        donee.action_register()
        code = donee.primary_registration_id
        donee.action_change_request()
        donee.date_of_birth = False
        self.assertEqual(self._run('test_umair'), donee)
        self.assertEqual((donee.state, donee.is_change_request), ('register', False))
        self.assertEqual(donee.primary_registration_id, code, 'the ID is kept')
        self.assertEqual(len(donee.registration_ids), 1)

    def test_failing_donee_does_not_stop_the_others(self):
        expired = self._created_by(self.umair, 'Expired', cnic_expiration=datetime.date(2020, 1, 1))
        good = self._created_by(self.umair, 'Good')
        self.assertEqual(self._run('test_umair'), good)
        self.assertEqual((expired.state, good.state), ('draft', 'register'))
        self.assertFalse(expired.registration_ids)

# -*- coding: utf-8 -*-
import datetime

from lxml import etree

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestSadqaEJariya(TransactionCase):
    """Sadqa e Jariya on the current code base: a Record Search programme of
    the dynamic profile (tags added, never replaced; one contact per person),
    its own profile popup, the tier access structure and the search views."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.tag = ref('bn_sadqa_e_jariya.sadqa_jariya_partner_category')
        cls.donee = ref('bn_profile_management.donee_partner_category')
        cls.institute = ref('bn_profile_management.coorporate_institute_partner_category')
        cls.welfare = ref('bn_profile_management.welfare_partner_category')
        cls.individual = ref('bn_profile_management.individual_partner_category')
        cls.area = cls.env['sadqa.jariya.area'].create({'name': 'Test Area'})

        def user(login, *groups):
            return cls.env['res.users'].create({
                'all_nodes': True,
                'name': login, 'login': login,
                'groups_id': [(6, 0, [ref('base.group_user').id] + [ref(g).id for g in groups])]})
        cls.user = user('sq_user', 'bn_sadqa_e_jariya.group_institutional_disbursement')
        cls.auditor = user('sq_audit', 'bn_sadqa_e_jariya.sadqa_e_jariya_audit_group')
        cls.admin = user('sq_admin', 'bn_sadqa_e_jariya.sadqa_e_jariya_admin_group')
        cls.cashier = user('sq_pos', 'point_of_sale.group_pos_user')
        cls.employee = user('sq_none')

    def _institution(self, name):
        """A registered Sadqa e Jariya donee (Donee, Corporate / Institute, Sadqa-e-Jaria)"""
        partner = self.env['res.partner'].create({
            'name': name, 'category_id': [(6, 0, (self.donee | self.institute | self.tag).ids)]})
        partner.state = 'register'
        return partner

    def _search(self, **vals):
        wizard = self.env['confirm.search'].create(dict({
            'registration_type': 'donee', 'search_type': 'mobile_no', 'program_id': self.tag.id,
            'country_code_id': self.env.ref('base.pk').id}, **vals))
        return wizard, wizard.action_confirm()

    # ------------------------------------------------------------------
    def test_programme_configured(self):
        Tag = self.env['res.partner.category']
        self.assertEqual(Tag._record_search_program('sadqa_e_jariya'), self.tag)
        self.assertEqual((self.tag.registration_role, self.tag.registration_kind), ('donee', 'institution'))
        self.assertEqual(set(self.tag.registration_required_field_ids.mapped('name')),
                         {'mobile', 'street', 'city', 'cnic_no', 'date_of_birth', 'nearest_land_mark'})
        # the menu presets the programme
        wizard = self.env['record.search'].with_context(
            default_program_code='sadqa_e_jariya', default_program_locked=True).create({'search_type': 'mobile_no'})
        self.assertEqual(wizard.program_id, self.tag)

    def test_new_institution_from_record_search(self):
        _wizard, action = self._search(mobile_no='03001110001')
        self.assertEqual(action['view_id'], self.env.ref('bn_sadqa_e_jariya.sadqa_jariya_profile_popup_form').id)
        self.assertTrue(action['context']['sadqa_jariya_profile'])
        tags = set(action['context']['default_category_id'][0][2])
        self.assertEqual(tags, {self.donee.id, self.institute.id, self.tag.id})
        partner = self.env['res.partner'].with_context(**action['context']).create({'name': 'Masjid Test'})
        self.assertTrue(partner.is_sadqa_jariya_donee)
        self.assertEqual(partner.mobile, '3001110001')

    def test_existing_person_keeps_other_programmes(self):
        """A Welfare donee applying for Sadqa e Jariya: the same contact, its
        tags are added (Welfare stays), and it now counts two programmes."""
        person = self.env['res.partner'].create({
            'name': 'Welfare Person', 'mobile': '3001110002', 'country_code_id': self.env.ref('base.pk').id,
            'category_id': [(6, 0, (self.donee | self.individual | self.welfare).ids)],
            'date_of_birth': datetime.date(1980, 1, 1)})
        count = self.env['res.partner'].search_count([])
        _wizard, action = self._search(mobile_no='0300-1110002')
        self.assertEqual(action['res_id'], person.id)
        self.assertEqual(self.env['res.partner'].search_count([]), count, 'no second contact')
        self.assertTrue({self.welfare, self.tag, self.donee} <= set(person.category_id))
        self.assertEqual(person.registered_program_ids, self.welfare | self.tag)
        self.assertEqual(person.registered_program_count, 2)

    def test_register_requires_institution_fields(self):
        partner = self.env['res.partner'].create({
            'name': 'Madrasa Test', 'mobile': '3001110003', 'country_code_id': self.env.ref('base.pk').id,
            'category_id': [(6, 0, (self.donee | self.institute | self.tag).ids)]})
        self.assertIn(',nearest_land_mark,', partner.profile_required_field_names)
        with self.assertRaises(ValidationError):
            partner.action_register()
        partner.write({'sadqa_contact_person': 'Imam', 'sadqa_area_id': self.area.id, 'street': 'Street 1',
                       'city': 'Karachi', 'cnic_no': '42101-1110003-1', 'nearest_land_mark': 'Park',
                       'date_of_birth': datetime.date(2010, 1, 1)})
        with self.assertRaises(ValidationError, msg='the manager must be 18'):
            partner.action_register()

    def test_scheduled_register_skips_empty_fields(self):
        def institution(name, **vals):
            return self.env['res.partner'].with_user(self.admin).sudo().create({
                'name': name, 'category_id': [(6, 0, (self.donee | self.institute | self.tag).ids)], **vals})
        empty = institution('Madrasa Empty')
        minor = institution('Madrasa Minor', date_of_birth=datetime.date.today() - datetime.timedelta(days=3650))
        self.assertEqual(self.env['res.partner']._cron_register_draft_donees(['sq_admin']), empty)
        self.assertEqual((empty.state, minor.state), ('register', 'draft'))

    def test_profile_form_views(self):
        Partner = self.env['res.partner']
        for xmlid in ('bn_profile_management.profile_management_view_form',
                      'bn_sadqa_e_jariya.sadqa_jariya_profile_popup_form'):
            arch = etree.fromstring(Partner.get_views([(self.env.ref(xmlid).id, 'form')])['views']['form']['arch'])
            contact = arch.xpath('//field[@name="sadqa_contact_person"]')
            self.assertTrue(contact, xmlid)
            # a person's details are kept off an institution, on top of the tag rule
            gender = arch.xpath('//notebook//field[@name="gender"]')[0]
            self.assertIn('is_sadqa_jariya_donee', gender.get('invisible'))
            self.assertIn('profile_visible_form_field_names', gender.get('invisible'))
            # required by the Sadqa-e-Jaria tag until registered
            landmark = arch.xpath('//field[@name="nearest_land_mark"]')[0]
            self.assertIn("',nearest_land_mark,' in (profile_required_field_names or '')", landmark.get('required'))
        popup = etree.fromstring(Partner.get_views(
            [(self.env.ref('bn_sadqa_e_jariya.sadqa_jariya_profile_popup_form').id, 'form')])['views']['form']['arch'])
        self.assertTrue(popup.xpath('//footer/button[@name="action_sadqa_profile_save"]'))
        # Send Profile Form is for Sadqa e Jariya users only
        for user, shown in ((self.user, True), (self.employee, False)):
            arch = etree.fromstring(Partner.with_user(user).get_views(
                [(self.env.ref('bn_profile_management.profile_management_view_form').id, 'form')])['views']['form']['arch'])
            self.assertEqual(bool(arch.xpath('//button[@name="action_send_sadqa_profile_form"]')), shown, user.login)

    def test_access_tiers(self):
        donee = self._institution('Access Masjid')
        application = self.env['sadqa.jariya'].with_user(self.user).create({'donee_id': donee.id})
        application.with_user(self.user).write({'hod_remarks': 'ok'})
        self.assertEqual(application.with_user(self.auditor).read(['name'])[0]['id'], application.id)
        with self.assertRaises(AccessError):
            application.with_user(self.auditor).write({'hod_remarks': 'no'})
        with self.assertRaises(AccessError):
            self.env['sadqa.jariya'].with_user(self.employee).search([])
        # who creates an application deletes it while it is a Draft
        draft = self.env['sadqa.jariya'].with_user(self.user).create({'donee_id': donee.id})
        draft.with_user(self.user).unlink()
        self.assertFalse(draft.exists())
        with self.assertRaises(AccessError):
            self.env['sadqa.jariya.area'].with_user(self.user).create({'name': 'X'})
        self.env['sadqa.jariya.area'].with_user(self.admin).create({'name': 'Admin Area'})
        # paid through the bank, not at the POS: a cashier has no access
        line = self.env['sadqa.jariya.line'].create({'application_id': application.id, 'collection_point': 'bank'})
        with self.assertRaises(AccessError):
            line.with_user(self.cashier).action_disbursed()
        self.assertFalse(self.env.ref('bn_sadqa_e_jariya.group_sadqa_jariya_pos_action', raise_if_not_found=False))
        line.action_disbursed()
        self.assertEqual(line.state, 'disbursed')
        # tiers: Administrator = Manager + Audit; Manager = User
        admin_groups = self.admin.groups_id
        self.assertIn(self.env.ref('bn_sadqa_e_jariya.group_institutional_disbursement'), admin_groups)
        self.assertIn(self.env.ref('bn_sadqa_e_jariya.sadqa_e_jariya_audit_group'), admin_groups)
        self.assertNotIn(self.env.ref('bn_sadqa_e_jariya.sadqa_e_jariya_root_group'), admin_groups,
                         'the Menu group is given explicitly')

    def test_search_views_and_form_tabs(self):
        for model, xmlid in (('sadqa.jariya', 'sadqa_jariya_view_search'),
                             ('sadqa.jariya.line', 'sadqa_jariya_line_view_search'),
                             ('sadqa.jariya.recurring.line', 'sadqa_jariya_recurring_line_view_search'),
                             ('sadqa.jariya.fetch.log', 'sadqa_jariya_fetch_log_view_search')):
            view = self.env.ref('bn_sadqa_e_jariya.' + xmlid)
            self.assertTrue(self.env[model].get_views([(view.id, 'search')])['views']['search']['arch'])
        donee = self._institution('Form Masjid')
        with_form, without = self.env['sadqa.jariya'].create([{'donee_id': donee.id}, {'donee_id': donee.id}])
        form = self.env['sadqa.jariya.form'].create({
            'application_id': with_form.id, 'submission': 'donee', 'account_title': 'Masjid Trust A'})
        self.assertEqual(with_form.donee_form_id, form)
        self.assertEqual(with_form.donee_form_account_title, 'Masjid Trust A')
        Application = self.env['sadqa.jariya']
        self.assertIn(with_form, Application.search([('donee_form_id', '=', form.id)]))
        found = Application.search([('id', 'in', (with_form | without).ids), ('donee_form_id', '=', False)])
        self.assertEqual(found, without)
        # editing the form updates the tab
        form.account_title = 'Masjid Trust B'
        self.assertEqual(with_form.donee_form_account_title, 'Masjid Trust B')

    def test_role_steps_need_their_role(self):
        """HOD / Committee / Member steps are refused to a plain User, even over RPC."""
        hod = self.env['res.users'].create({
            'name': 'sq_hod', 'login': 'sq_hod', 'all_nodes': True,
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('bn_sadqa_e_jariya.group_sadqa_jariya_hod').id])]})
        application = self.env['sadqa.jariya'].create({
            'donee_id': self._institution('Role Masjid').id, 'hod_remarks': 'ok'})
        application.state = 'hod_approve'
        for method in ('action_move_to_committee', 'action_committee_decision', 'action_approve'):
            with self.assertRaises(UserError, msg=method):
                getattr(application.with_user(self.user), method)()
        self.assertTrue(hod.has_group('bn_sadqa_e_jariya.group_institutional_disbursement'), 'HOD implies User')
        application.with_user(hod).action_move_to_committee()
        self.assertEqual(application.state, 'committee_approval')

    def test_pos_documents_of_session_and_shop(self):
        """A record made at a POS session shows on that session and on its POS
        (POS Documents), and opens from there."""
        config = self.env['pos.config'].create({'name': 'Sadqa Test Shop'})
        session = self.env['pos.session'].create({'config_id': config.id})
        application = self.env['sadqa.jariya'].create({'donee_id': self._institution('POS Masjid').id})
        line = self.env['sadqa.jariya.line'].create({'application_id': application.id, 'pos_session_id': session.id})
        self.assertEqual(line.pos_config_id, config)
        self.assertEqual(session.pos_document_count, 1)
        self.assertEqual(config.pos_document_count, 1)
        action = config.action_view_pos_documents()
        rows = self.env['pos.document'].search(action['domain'])
        self.assertEqual((rows.res_model, rows.res_id, rows.link), ('sadqa.jariya.line', line.id, 'session'))
        self.assertIn(application.name, rows.name)
        self.assertEqual(rows.action_open_document()['res_id'], line.id)
        for model, xmlid in (('pos.session', 'point_of_sale.view_pos_session_form'),
                             ('pos.config', 'point_of_sale.pos_config_view_form')):
            arch = self.env[model].get_views([(self.env.ref(xmlid).id, 'form')])['views']['form']['arch']
            self.assertIn('action_view_pos_documents', arch, model)

    def test_steps_need_their_status(self):
        """Approve, Complete, Reject and Create Recurring Orders are refused in
        the wrong status, even over RPC (the buttons are only hidden)."""
        application = self.env['sadqa.jariya'].create({
            'donee_id': self._institution('Status Masjid').id, 'member_remarks': 'ok',
            'rejection_remarks': 'no', 'order_type': 'recurring',
            'account_title': 'Status Trust', 'account_number': '123'})
        with self.assertRaises(ValidationError):
            application.sudo().action_approve()  # Draft, not Final Approval
        with self.assertRaises(ValidationError):
            application.action_reject()  # Draft
        with self.assertRaises(ValidationError):
            application.action_create_recurring_order()  # not Approved
        application.state = 'inquiry'
        with self.assertRaises(ValidationError):
            application.action_complete()  # only from Draft
        application.action_reject()
        self.assertEqual(application.state, 'reject')

    def test_documents_kept_once_decided(self):
        """Documents can be removed while the application is under review, not
        once it is decided (only a Sadqa e Jariya Admin can)."""
        application = self.env['sadqa.jariya'].create({'donee_id': self._institution('Doc Masjid').id})
        Document = self.env['sadqa.jariya.document'].with_user(self.user)
        draft_doc = Document.create({'application_id': application.id, 'document_type': 'other'})
        draft_doc.unlink()
        decided_doc = Document.create({'application_id': application.id, 'document_type': 'other'})
        application.state = 'approve'
        with self.assertRaises(UserError):
            decided_doc.unlink()

    def test_reopened_inquiry_is_decided_again(self):
        """Reopen Inquiry: the previous HOD / Committee remarks and the members'
        decisions are kept in the chatter and cleared, so the committee cannot be
        completed on decisions about the previous inquiry."""
        application = self.env['sadqa.jariya'].create({
            'donee_id': self._institution('Reopen Masjid').id, 'hod_remarks': 'old hod', 'committee_remarks': 'old committee'})
        member = self.env['sadqa.jariya.committee.member'].create({
            'employee_id': self.env['hr.employee'].create({'name': 'Reopen Member'}).id})
        line = self.env['sadqa.jariya.committee.line'].create({
            'application_id': application.id, 'member_id': member.id, 'is_approved': True, 'remarks': 'yes'})
        messages = len(application.message_ids)
        application._reset_decisions_for_new_inquiry()
        self.assertFalse(application.hod_remarks or application.committee_remarks)
        self.assertFalse(line.is_approved or line.is_rejected or line.remarks)
        self.assertGreater(len(application.message_ids), messages, 'the previous decisions are logged')
        self.assertTrue(any('old committee' in (m.body or '') and 'Reopen Member' in (m.body or '')
                            for m in application.message_ids))


    def test_bank_line_disbursed_once_bill_fully_paid(self):
        # The daily job bills an approved Bank line; a partial payment leaves it Delivered,
        # full payment disburses the line and the application
        expense = self.env['account.account'].search([('account_type', '=', 'expense'), ('company_id', '=', self.env.company.id)], limit=1)
        product = self.env['product.product'].create({'name': 'SJ Support T', 'list_price': 1000, 'detailed_type': 'service',
                                                      'property_account_expense_id': expense.id})
        product.product_tmpl_id.is_sadqa_jariya = True
        application = self.env['sadqa.jariya'].create({'donee_id': self._institution('Bank Masjid').id})
        line = self.env['sadqa.jariya.line'].create({
            'application_id': application.id, 'product_id': product.id, 'quantity': 1,
            'disbursement_category_id': self.env.ref('bn_sadqa_e_jariya.disbursement_category_cash').id})
        self.assertEqual(line.collection_point, 'bank')
        application.sudo().write({'state': 'approve', 'order_type': 'one_time'})
        self.env['sadqa.jariya.line']._auto_create_bank_bills()
        bill = line.bill_id
        self.assertEqual((bill.state, bill.amount_total, line.state), ('posted', 1000, 'delivered'))
        Register = self.env['account.payment.register'].with_context(active_model='account.move', active_ids=bill.ids)
        Register.create({'amount': 400}).action_create_payments()
        self.assertEqual(line.state, 'delivered', 'partly paid')
        Register.create({}).action_create_payments()
        self.assertEqual((line.state, application.state), ('disbursed', 'disbursed'))

    def test_bank_bill_needs_the_product_expense_account(self):
        # never "the first expense account found": without one on the product (or its
        # category) the bill is refused and the line waits
        category = self.env['product.category'].create({'name': 'SJ No Account T'})
        category.property_account_expense_categ_id = False  # no company default either
        product = self.env['product.product'].create({'name': 'SJ No Account T', 'list_price': 500, 'detailed_type': 'service',
                                                      'categ_id': category.id})
        product.product_tmpl_id.is_sadqa_jariya = True
        application = self.env['sadqa.jariya'].create({'donee_id': self._institution('No Account Masjid').id})
        line = self.env['sadqa.jariya.line'].create({
            'application_id': application.id, 'product_id': product.id, 'quantity': 1,
            'disbursement_category_id': self.env.ref('bn_sadqa_e_jariya.disbursement_category_cash').id})
        with self.assertRaises(UserError):
            line._create_bill()
        application.sudo().write({'state': 'approve', 'order_type': 'one_time'})
        self.env['sadqa.jariya.line']._auto_create_bank_bills()
        self.assertFalse(line.bill_id)
        self.assertEqual(line.state, 'draft')

    # --- Settings > SMS & WhatsApp switched off -----------------------------------
    def test_portal_login_by_hand_when_messaging_off(self):
        """WhatsApp and SMS off: the password is still reset on the portal and the
        officer is shown the login to give the donee (no message is sent)."""
        from unittest.mock import patch
        self.env.company.write({'send_sms': False, 'send_whatsapp': False})
        donee = self._institution('Switch Masjid')
        donee.write({'mobile': '3001234567', 'sadqa_portal_login': 'switch@portal.test'})
        application = self.env['sadqa.jariya'].create({'donee_id': donee.id})
        self.assertIsNone(application._portal_login_channel())
        Model = type(application)
        with patch.object(Model, '_portal_call', return_value={}) as portal, \
                patch('requests.get') as get, patch('requests.post') as post:
            action = application.action_reset_portal_password()
            portal.assert_called_once()
            get.assert_not_called()
            post.assert_not_called()
        password = portal.call_args[0][1]['password']
        self.assertTrue(action['params']['sticky'])
        self.assertIn('switch@portal.test', action['params']['message'])
        self.assertIn(password, action['params']['message'])
        self.assertNotIn(password, ' '.join(application.message_ids.mapped('body')), 'not kept on the chatter')
        # SMS back on: the login goes by SMS
        self.env.company.send_sms = True
        self.assertEqual(application._portal_login_channel(), 'SMS')
        # profile form: WhatsApp off is reported, not sent
        self.env.company.send_whatsapp = False
        with self.assertRaisesRegex(UserError, 'switched off'):
            donee._send_sadqa_profile_whatsapp(self.env['ir.attachment'])

    # --- Portal Password group ----------------------------------------------------
    def test_portal_password_only_for_its_group(self):
        """Reset Portal Password keeps the donee's new portal password, even when its SMS
        fails. Only the Portal Password group reads it or sees it on the profile form;
        not even the Sadqa e Jariya Administrator."""
        from unittest.mock import patch
        from odoo.exceptions import AccessError
        self.env.company.write({'send_sms': True, 'send_whatsapp': False})
        donee = self._institution('Password Masjid')
        donee.write({'mobile': '3007654321', 'sadqa_portal_login': 'pw@portal.test'})
        application = self.env['sadqa.jariya'].create({'donee_id': donee.id})
        self.user.email = 'sq_user@test.example'   # the chatter needs the author's email
        with patch.object(type(application), '_portal_call', return_value={}) as portal, \
                patch.object(type(self.env['sms.service']), 'send_sms', side_effect=Exception('gateway down')):
            action = application.with_user(self.user).action_reset_portal_password()
        password = portal.call_args[0][1]['password']
        self.assertEqual(action['params']['type'], 'warning', 'a failed SMS warns, the reset stands')
        self.assertNotIn(password, ' '.join(application.message_ids.mapped('body')), 'not on the chatter')

        reader = self.env['res.users'].create({
            'all_nodes': True, 'name': 'sq_password', 'login': 'sq_password',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('bn_sadqa_e_jariya.group_institutional_disbursement').id,
                                  self.env.ref('bn_sadqa_e_jariya.group_sadqa_jariya_portal_password').id])]})
        self.assertEqual(donee.with_user(reader).sadqa_portal_password, password)
        for user in (self.user, self.admin):
            with self.assertRaises(AccessError):
                donee.with_user(user).read(['sadqa_portal_password'])

        view = self.env.ref('bn_profile_management.profile_management_view_form')
        for user, shown in ((reader, True), (self.admin, False)):
            arch = self.env['res.partner'].with_user(user).get_views([(view.id, 'form')])['views']['form']['arch']
            self.assertEqual('name="sadqa_portal_password"' in arch, shown)
            self.assertIn('name="sadqa_portal_login"', arch)

    def test_portal_login_falls_back_to_sms(self):
        """WhatsApp set up but failing: the login still reaches the donee by SMS"""
        from unittest.mock import patch
        self.env.company.write({
            'send_sms': True, 'send_whatsapp': True,
            'institution_login_whatsapp_template': 'login_tpl', 'institution_login_whatsapp_namespace': 'ns',
        })
        donee = self._institution('Fallback Masjid')
        donee.write({'mobile': '3001234567', 'sadqa_portal_login': 'fallback@portal.test'})
        application = self.env['sadqa.jariya'].create({'donee_id': donee.id})
        self.assertEqual(application._portal_login_channels(), ['WhatsApp', 'SMS'])
        WhatsApp, SMS = type(self.env['whatsapp.service']), type(self.env['sms.service'])
        with patch.object(type(application), '_portal_call', return_value={}), \
                patch.object(WhatsApp, 'send_text_template', side_effect=Exception('template rejected')), \
                patch.object(SMS, 'send_sms', return_value=True) as sms:
            action = application.action_reset_portal_password()
        sms.assert_called_once()
        self.assertEqual(action['params']['type'], 'warning')
        self.assertIn('SMS', action['params']['message'])
        self.assertIn('template rejected', action['params']['message'])
        # both fail: nothing reached the donee, the officer is warned (the reset stands)
        with patch.object(type(application), '_portal_call', return_value={}), \
                patch.object(WhatsApp, 'send_text_template', side_effect=Exception('template rejected')), \
                patch.object(SMS, 'send_sms', side_effect=Exception('no credit')):
            action = application.action_reset_portal_password()
        self.assertEqual(action['params']['type'], 'warning')
        self.assertIn('no credit', action['params']['message'])

    def test_reset_portal_password_from_list(self):
        """Reset Portal Password on several applications (list): each donee once, applications
        without a portal login or in draft left out, a refused donee does not stop the others,
        a message that cannot be sent stops the rest."""
        from unittest.mock import patch
        self.env.company.write({'send_sms': True, 'send_whatsapp': False})
        self.user.email = 'sq_user@test.example'   # the chatter needs the author's email
        Application = self.env['sadqa.jariya']

        def application(name, mobile, login=None, state='form_sent'):
            donee = self._institution(name)
            donee.write({'mobile': mobile, 'sadqa_portal_login': login})
            rec = Application.create({'donee_id': donee.id})
            rec.sudo().state = state
            return rec

        a1 = application('List Masjid A', '3001110001', 'a@portal.test')
        a2 = Application.create({'donee_id': a1.donee_id.id})
        a2.sudo().state = 'form_sent'
        b = application('List Masjid B', '3001110002', 'b@portal.test')
        no_login = application('List Masjid C', '3001110003')
        draft = application('List Masjid D', '3001110004', 'd@portal.test', state='draft')
        selected = (a1 | a2 | b | no_login | draft).with_user(self.user)
        Model, SMS = type(Application), type(self.env['sms.service'])
        with patch.object(Model, '_portal_call', return_value={}) as portal, \
                patch.object(SMS, 'send_sms', return_value=True) as sms:
            action = selected.action_reset_portal_password()
        reset = {call[0][1]['doneeOdooId']: call[0][1]['password'] for call in portal.call_args_list}
        self.assertEqual(set(reset), {a1.donee_id.id, b.donee_id.id}, 'each donee once, only those with a login')
        self.assertEqual(sms.call_count, 2)
        self.assertEqual(a1.donee_id.sudo().sadqa_portal_password, reset[a1.donee_id.id])
        self.assertEqual(b.donee_id.sudo().sadqa_portal_password, reset[b.donee_id.id])
        self.assertEqual(action['params']['type'], 'success')
        self.assertIn('2 donee(s)', action['params']['message'])
        self.assertIn('2 application(s) left out', action['params']['message'])

        # the portal refuses B: A is still reset
        def refuse_b(operation, payload):
            if payload['doneeOdooId'] == b.donee_id.id:
                raise UserError('donee not found')
            return {}
        with patch.object(Model, '_portal_call', side_effect=refuse_b), \
                patch.object(SMS, 'send_sms', return_value=True) as sms:
            action = (a1 | b).with_user(self.user).action_reset_portal_password()
        self.assertEqual(sms.call_count, 1)
        self.assertEqual(action['params']['type'], 'warning')
        self.assertTrue(action['params']['sticky'])
        self.assertIn('List Masjid B: donee not found', action['params']['message'])

        # SMS down: the first donee is reset (and told it was not sent), the rest left as they were
        before = b.donee_id.sudo().sadqa_portal_password
        with patch.object(Model, '_portal_call', return_value={}) as portal, \
                patch.object(SMS, 'send_sms', side_effect=Exception('gateway down')):
            action = (a1 | b).with_user(self.user).action_reset_portal_password()
        portal.assert_called_once()
        self.assertEqual(b.donee_id.sudo().sadqa_portal_password, before)
        self.assertIn('gateway down', action['params']['message'])
        self.assertIn('Stopped, not reset: List Masjid B', action['params']['message'])

        # nothing to reset / messaging off: refused before the portal is called
        with patch.object(Model, '_portal_call') as portal:
            with self.assertRaisesRegex(UserError, 'Send Form first'):
                (no_login | draft).action_reset_portal_password()
            self.env.company.send_sms = False
            with self.assertRaisesRegex(UserError, 'one at a time'):
                (a1 | b).action_reset_portal_password()
            portal.assert_not_called()

    def test_send_form_from_list(self):
        """Send Form on several applications (list): only completed ones are sent, one that misses
        a field or that the portal refuses does not stop the others, a login that cannot be sent
        stops the rest; a donee with two applications keeps one login."""
        from unittest.mock import patch
        self.env.company.write({'send_sms': True, 'send_whatsapp': False,
                                'institution_portal_email_domain': 'portal.test'})
        self.user.email = 'sq_user@test.example'   # the chatter needs the author's email
        Application = self.env['sadqa.jariya']

        def application(name, mobile, state='completed', donee=None, **vals):
            if not donee:
                donee = self._institution(name)
                donee.write({'mobile': mobile, 'cnic_no': '42101-%s-1' % mobile[-7:]})
            rec = Application.create(dict({'donee_id': donee.id, 'institution_category': 'masjid'}, **vals))
            rec.sudo().state = state
            return rec

        a1 = application('Bulk Masjid A', '3002220001')
        a2 = application('', '', donee=a1.donee_id)
        b = application('Bulk Masjid B', '3002220002')
        no_type = application('Bulk Masjid C', '3002220003', institution_category=False)
        draft = application('Bulk Masjid D', '3002220004', state='draft')
        Model, SMS = type(Application), type(self.env['sms.service'])

        def created(operation, payload):
            return {'id': 'P-%s' % payload['odooId'], 'status': 'form_sent'}
        with patch.object(Model, '_portal_call', side_effect=created) as portal, \
                patch.object(SMS, 'send_sms', return_value=True) as sms:
            action = (a1 | a2 | b | no_type | draft).with_user(self.user).action_send_institution_form()
        self.assertEqual([call[0][1]['odooId'] for call in portal.call_args_list], [a1.id, a2.id, b.id])
        self.assertEqual(sms.call_count, 3)
        self.assertEqual((a1 | a2 | b).mapped('state'), ['form_sent'] * 3)
        self.assertEqual((no_type | draft).mapped('state'), ['completed', 'draft'])
        self.assertEqual(a1.portal_application_id, 'P-%s' % a1.id)
        # one login per donee: the second application reuses it, the kept password stays
        login, password = a1.donee_id.sadqa_portal_login, a1.donee_id.sudo().sadqa_portal_password
        self.assertTrue(login.endswith('@portal.test'))
        self.assertEqual(portal.call_args_list[1][0][1]['credentials']['email'], login)
        self.assertEqual(portal.call_args_list[0][0][1]['credentials']['password'], password)
        self.assertIn('Use your existing password', sms.call_args_list[1][0][1])
        self.assertEqual(action['params']['type'], 'warning')
        self.assertIn('3 application(s)', action['params']['message'])
        self.assertIn('1 application(s) left out', action['params']['message'])
        self.assertIn('%s (Bulk Masjid C)' % no_type.name, action['params']['message'])

        # the portal refuses one: the other is still sent
        c1, c2 = application('Bulk Masjid E', '3002220005'), application('Bulk Masjid F', '3002220006')

        def refuse_c1(operation, payload):
            if payload['odooId'] == c1.id:
                raise UserError('CONFLICT already exists')
            return {}
        with patch.object(Model, '_portal_call', side_effect=refuse_c1), \
                patch.object(SMS, 'send_sms', return_value=True) as sms:
            action = (c1 | c2).with_user(self.user).action_send_institution_form()
        self.assertEqual((c1.state, c2.state), ('completed', 'form_sent'))
        self.assertEqual(sms.call_count, 1)
        self.assertTrue(action['params']['sticky'])
        self.assertIn('CONFLICT already exists', action['params']['message'])

        # SMS down: the first form stays sent (Reset Portal Password), the rest is not sent
        d1, d2 = application('Bulk Masjid G', '3002220007'), application('Bulk Masjid H', '3002220008')
        with patch.object(Model, '_portal_call', return_value={}) as portal, \
                patch.object(SMS, 'send_sms', side_effect=Exception('gateway down')):
            action = (d1 | d2).with_user(self.user).action_send_institution_form()
        portal.assert_called_once()
        self.assertEqual((d1.state, d2.state), ('form_sent', 'completed'))
        self.assertIn('gateway down', action['params']['message'])
        self.assertIn('Stopped, not sent: %s' % d2.name, action['params']['message'])

        # nothing completed / messaging off: refused before the portal is called
        with patch.object(Model, '_portal_call') as portal:
            with self.assertRaisesRegex(UserError, 'None of the selected applications is completed'):
                (a1 | draft).action_send_institution_form()
            self.env.company.send_sms = False
            with self.assertRaisesRegex(UserError, 'one at a time'):
                (no_type | d2).action_send_institution_form()
            portal.assert_not_called()

        # the list shows the button to the Sadqa e Jariya user
        view = self.env.ref('bn_sadqa_e_jariya.sadqa_jariya_view_tree')
        arch = etree.fromstring(Application.with_user(self.user).get_views([(view.id, 'tree')])['views']['tree']['arch'])
        self.assertTrue(arch.xpath('//header/button[@name="action_send_institution_form"]'))

    def test_hod_lines_take_the_bank_category_after_a_rename(self):
        """HOD lines get the module's own Bank category (by xml id), renamed or not."""
        bank = self.env.ref('bn_sadqa_e_jariya.disbursement_category_cash')
        bank.name = 'Bank Transfer'
        self.env['product.product'].create({'name': 'SJ HOD T', 'is_sadqa_jariya_hod': True})
        application = self.env['sadqa.jariya'].create({'donee_id': self._institution('SJ Bank Inst').id})
        application._add_hod_lines()
        hod = application.line_ids.filtered('is_hod')
        self.assertTrue(hod)
        self.assertEqual(hod.disbursement_category_id, bank)

    def test_in_kind_delivery_source_chosen_on_the_transfer(self):
        """An In Kind line has a Warehouse and Source Location (the user's lists;
        it starts with the warehouse holding the goods): its delivery leaves from
        there; the storekeeper may change the source on the transfer (the line
        follows); done disburses, cancelled goes back to Draft."""
        self.assertIn('source_location_id', self.env['sadqa.jariya.line']._fields)
        plan = self.env['account.analytic.plan'].search([('name', '=', 'Location')], limit=1) \
            or self.env['account.analytic.plan'].create({'name': 'Location'})
        branch = self.env['account.analytic.account'].create({'name': 'SJ Branch', 'plan_id': plan.id})
        warehouse = self.env['stock.warehouse'].create({'name': 'SJ WH', 'code': 'SJW', 'node_id': branch.id})
        shelf = self.env['stock.location'].create({'name': 'SJ Shelf', 'location_id': warehouse.lot_stock_id.id})
        product = self.env['product.product'].create({'name': 'SJ Fan', 'detailed_type': 'product'})
        product.product_tmpl_id.is_sadqa_jariya = True
        self.env['stock.quant']._update_available_quantity(product, warehouse.lot_stock_id, 5)
        self.env['stock.quant']._update_available_quantity(product, shelf, 5)
        application = self.env['sadqa.jariya'].create({'donee_id': self._institution('Kind Masjid').id})
        in_kind = self.env.ref('bn_sadqa_e_jariya.disbursement_category_in_kind')
        line = self.env['sadqa.jariya.line'].create({
            'application_id': application.id, 'product_id': product.id, 'quantity': 3,
            'disbursement_category_id': in_kind.id, 'analytic_account_id': branch.id})
        self.assertEqual(line.warehouse_id, warehouse)
        line.source_location_id = shelf
        line.action_delivered()
        picking = self.env['stock.picking'].search([('sadqa_jariya_line_id', '=', line.id)])
        self.assertEqual(picking.picking_type_id.warehouse_id, warehouse)
        self.assertEqual(picking.location_id, shelf, 'from the line\'s Source Location')
        picking.location_id = warehouse.lot_stock_id
        self.assertEqual(line.source_location_id, warehouse.lot_stock_id, 'the line follows its transfer')
        self.assertEqual(picking.state, 'assigned')
        self.assertEqual(line.state, 'delivered')
        picking.action_cancel()
        self.assertEqual(line.state, 'draft', 'cancelled: delivered again')
        line.action_delivered()
        picking = self.env['stock.picking'].search([('sadqa_jariya_line_id', '=', line.id), ('state', '!=', 'cancel')])
        picking.location_id = shelf
        self.assertEqual(picking.move_line_ids.location_id, shelf)
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        self.assertEqual(product.with_context(location=shelf.id).qty_available, 2)
        self.assertEqual(line.state, 'disbursed')

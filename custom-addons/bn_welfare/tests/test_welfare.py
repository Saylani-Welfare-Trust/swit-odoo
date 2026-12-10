# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestWelfare(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.donee = cls.env['res.partner'].create({'name': 'Welfare Donee T'})
        cls.product = cls.env['product.product'].create({'name': 'Ration T', 'list_price': 100})
        cls.product.product_tmpl_id.is_welfare = True  # welfare lines take Is Welfare products
        cls.cash = ref('bn_welfare.disbursement_category_Cash')

        def user(login, *groups):
            return cls.env['res.users'].create({'name': login, 'login': login, 'all_nodes': True, 'groups_id': [
                (6, 0, [ref('base.group_user').id] + [ref('bn_welfare.%s' % g).id for g in groups])]})
        cls.user = user('wf_t_user', 'group_bn_welfare_user')
        cls.committee = user('wf_t_com', 'group_bn_welfare_committee')
        cls.hod = user('wf_t_hod', 'group_welfare_hod')
        cls.member = user('wf_t_mem', 'group_welfare_member')
        cls.plain = cls.env['res.users'].create({'name': 'plain', 'login': 'wf_t_plain', 'all_nodes': True, 'groups_id': [(6, 0, [ref('base.group_user').id])]})

    def _welfare(self, order_type='one_time', amount=100):
        welfare = self.env['welfare'].create({'donee_id': self.donee.id, 'order_type': order_type})
        self.env['welfare.line'].create({
            'welfare_id': welfare.id, 'product_id': self.product.id, 'quantity': 1, 'amount': amount,
            'disbursement_category_id': self.cash.id, 'collection_point': 'branch',
            'recurring_duration': '3_M' if order_type == 'recurring' else False,
            'collection_date': '2026-10-01',
        })
        for doc in ('application_form', 'frc', 'electricity_bill', 'gas_bill', 'family_cnic'):
            self.env['welfare.document.image'].create({'welfare_id': welfare.id, 'document_type': doc})
        return welfare

    def test_complete_needs_a_product_on_every_line(self):
        """A line without a product is found at Complete, not at the bill after all
        the approvals (where it failed with no product named)."""
        welfare = self._welfare()
        welfare.welfare_line_ids.product_id = False
        with self.assertRaisesRegex(ValidationError, 'Select a Product'):
            welfare.with_user(self.user).action_complete()
        self.assertEqual(welfare.state, 'draft')
        welfare.welfare_line_ids.product_id = self.product
        welfare.with_user(self.user).action_complete()
        self.assertEqual(welfare.state, 'completed')

    def _to_hod(self, welfare):
        welfare.with_user(self.user).action_complete()
        welfare.write({'state': 'inquiry'})  # portal inquiry is external
        with self.assertRaises(AccessError):
            welfare.with_user(self.plain).action_committee_approval()
        welfare.with_user(self.user).action_committee_approval()
        welfare.committee_remarks = 'ok'
        with self.assertRaises(AccessError):
            welfare.with_user(self.user).action_move_to_hod()
        welfare.with_user(self.committee).action_move_to_hod()
        self.assertEqual(welfare.state, 'hod_approve')

    def test_workflow_and_payment_rules(self):
        welfare = self._welfare()
        with self.assertRaises(UserError):
            welfare.action_approve()  # still Draft
        self._to_hod(welfare)
        line = welfare.welfare_line_ids.filtered(lambda l: not l.is_hod)
        with self.assertRaises(ValidationError):
            line.action_disbursed()  # not approved yet
        welfare.hod_remarks = 'ok'
        with self.assertRaises(AccessError):
            welfare.with_user(self.member).action_move_to_member()
        welfare.with_user(self.hod).action_move_to_member()
        self.assertIn(welfare.state, ('approve', 'mem_approve'))
        if welfare.state == 'mem_approve':
            welfare.member_remarks = 'ok'
            welfare.with_user(self.member).action_approve()
        welfare.welfare_line_ids.filtered(lambda l: l.state == 'draft').action_disbursed()
        self.assertEqual(welfare.state, 'disbursed')
        with self.assertRaises(UserError):
            welfare.unlink()

    def test_recurring_orders_created_once(self):
        welfare = self._welfare('recurring')
        self._to_hod(welfare)
        welfare.hod_remarks = 'ok'
        welfare.with_user(self.hod).action_move_to_member()
        if welfare.state == 'mem_approve':
            welfare.member_remarks = 'ok'
            welfare.with_user(self.member).action_approve()
        welfare.with_user(self.user).action_create_recurring_order()
        self.assertEqual(welfare.state, 'recurring')
        self.assertEqual(len(welfare.welfare_recurring_line_ids), 3)
        with self.assertRaises(UserError):
            welfare.with_user(self.user).action_create_recurring_order()

    def test_delete_and_reject(self):
        draft = self._welfare()
        draft.unlink()
        welfare = self._welfare()
        self._to_hod(welfare)
        with self.assertRaises(ValidationError):
            welfare.with_user(self.hod).action_reject()  # remarks required
        welfare.rejection_remarks = 'no'
        with self.assertRaises(AccessError):
            welfare.with_user(self.user).action_reject()
        welfare.with_user(self.hod).action_reject()
        self.assertEqual(welfare.state, 'reject')

    def test_line_products_of_the_programme(self):
        """A welfare line takes an Is Welfare product of its application type's
        category, also when saved by import / RPC."""
        welfare = self.env['welfare'].create({'donee_id': self.donee.id, 'order_type': 'one_time'})
        Line = self.env['welfare.line']
        other = self.env['product.product'].create({'name': 'Not Welfare T'})
        with self.assertRaises(ValidationError):
            Line.create({'welfare_id': welfare.id, 'product_id': other.id, 'quantity': 1, 'amount': 1})
        food = self.env['product.category'].create({'name': 'WF Food'})
        app_type = self.env['disbursement.application.type'].create({'name': 'WF Food Type', 'product_category_id': food.id})
        with self.assertRaises(ValidationError):  # Is Welfare, but not in the type's category
            Line.create({'welfare_id': welfare.id, 'product_id': self.product.id, 'quantity': 1, 'amount': 1,
                         'disbursement_application_type_id': app_type.id})
        rice = self.env['product.category'].create({'name': 'WF Rice', 'parent_id': food.id})
        self.product.categ_id = rice  # sub-category of the type's category
        Line.create({'welfare_id': welfare.id, 'product_id': self.product.id, 'quantity': 1, 'amount': 1,
                     'disbursement_application_type_id': app_type.id})

    def test_send_for_inquiry_needs_products(self):
        """A line without product stops the send before any portal call; a cancelled one does not count."""
        self.donee.mobile = '3000000917'
        welfare = self._welfare()
        welfare.with_user(self.user).action_complete()
        line = self.env['welfare.line'].create({'welfare_id': welfare.id, 'quantity': 1, 'amount': 1})
        with patch.object(type(welfare), '_make_sadqa_api_call') as call:
            action = welfare.with_user(self.user).action_send_for_inquiry()
        call.assert_not_called()
        self.assertIn('line 2', action['params']['message'])
        self.assertEqual(welfare.state, 'completed')
        line.state = 'cancel'
        self.assertFalse(welfare._lines_without_product())
        products = welfare._portal_disbursement_info()['products']
        self.assertEqual([p['productId'] for p in products], [self.product.id])

    def test_wedding_lines_need_the_marriage_date(self):
        """Lines of the application types In Kind / Monetary Support Wedding need the Marriage Date,
        which goes to the portal; other types have none."""
        welfare = self._welfare()
        line = welfare.welfare_line_ids
        self.assertFalse(line.is_wedding_type)
        self.assertFalse(line.marriage_date)  # no default date any more
        AppType = self.env['disbursement.application.type']
        for name in ('In Kind Support Wedding', 'Monetary support Wedding'):
            wedding = AppType.create({'name': name})
            with self.assertRaisesRegex(ValidationError, 'Marriage Date is required'):
                line.write({'disbursement_application_type_id': wedding.id})
        line.write({'disbursement_application_type_id': wedding.id, 'marriage_date': '2026-12-20'})
        self.assertTrue(line.is_wedding_type)
        info = welfare._portal_disbursement_info()
        self.assertEqual(info['marriageDate'], '2026-12-20')
        self.assertEqual(info['products'][0]['marriageDate'], '2026-12-20')
        self.assertEqual(info['products'][0]['applicationType'], 'Monetary support Wedding')
        # checked after the portal info: the refused value stays behind in the transaction
        with self.assertRaisesRegex(ValidationError, 'Marriage Date is required'):
            line.marriage_date = False
        # saved before the date was required: stopped at Complete
        self.env.cr.execute("UPDATE welfare_line SET marriage_date = NULL WHERE id = %s", [line.id])
        line.invalidate_recordset(['marriage_date'])
        with self.assertRaisesRegex(ValidationError, 'Enter the Marriage Date'):
            welfare.with_user(self.user).action_complete()
        # another application type sends no marriage date
        line.write({'disbursement_application_type_id': AppType.create({'name': 'Ration'}).id})
        self.assertIsNone(welfare._portal_disbursement_info()['marriageDate'])

    def test_approval_certificate(self):
        """Move to Member prints the Approval Certificate; it renders, can be printed
        again once approved, never before, and never empty."""
        welfare = self._welfare()
        with self.assertRaises(UserError):
            welfare.action_print_approval_certificate()  # Draft: nothing approved
        self._to_hod(welfare)
        welfare.hod_remarks = 'ok'
        action = welfare.with_user(self.hod).action_move_to_member()
        certificate = self.env.ref('bn_welfare.action_report_welfare_approval_certificate')
        self.assertEqual(action.get('report_name'), certificate.report_name)
        if welfare.state == 'mem_approve':
            welfare.member_remarks = 'ok'
            action = welfare.with_user(self.member).action_approve()
            self.assertEqual(action.get('report_name'), certificate.report_name)
            self.assertTrue(action['data']['skip_paid_hod'], "after the Final Approval, without the HOD lines paid")
        html = certificate._render_qweb_html(certificate.report_name, welfare.ids,
                                              data=action.get('data'))[0].decode()
        self.assertIn('WELFARE APPROVAL CERTIFICATE', html)
        self.assertIn(self.donee.name, html)
        again = welfare.with_user(self.user).action_print_approval_certificate()
        self.assertEqual(again.get('report_name'), certificate.report_name)

        # waiting for the Final Approval without any HOD line: nothing approved, nothing printed
        pending = self._welfare()
        pending.write({'state': 'mem_approve'})
        pending.welfare_line_ids.filtered('is_hod').unlink()
        self.assertFalse(pending._has_approved_lines())
        with self.assertRaises(UserError):
            pending.action_print_approval_certificate()

    def test_collection_document_in_print_menu(self):
        """The Final Approval prints the certificate: the collection document stays in the Print menu."""
        report = self.env.ref('bn_welfare.action_report_welfare_collection_document')
        self.assertEqual(report.binding_model_id.model, 'welfare')

    def test_form_opens_for_internal_users(self):
        # The form shows the family, guarantor and education lines
        # (microfinance.* models): every user who can read a welfare must be
        # able to open it, not only Microfinance users
        welfare = self._welfare()
        self.env['microfinance.family'].create({'welfare_id': welfare.id, 'complete_name': 'Son T'})
        sadqa = self.env['res.users'].create({'name': 'sj', 'login': 'wf_t_sj', 'all_nodes': True, 'groups_id': [
            (6, 0, [self.env.ref('base.group_user').id, self.env.ref('bn_sadqa_e_jariya.group_sadqa_jariya_member').id])]})
        for user in (self.plain, self.user, self.member, sadqa):
            Welfare = self.env['welfare'].with_user(user)
            fields = [f for f in Welfare.get_views([(False, 'form')])['models']['welfare'] if f in Welfare._fields]
            spec = {f: ({'fields': {'display_name': {}}} if Welfare._fields[f].relational else {}) for f in fields}
            self.env.invalidate_all()
            data = Welfare.browse(welfare.id).web_read(spec)[0]
            self.assertEqual(len(data['family_line_ids']), 1, user.login)

    def test_register_opens_application(self):
        # After Register, the welfare donee's new application opens
        self.assertIs(self.donee._profile_after_register(self.env['res.partner']), True)  # none yet
        welfare = self.donee.with_user(self.user).action_welfare_application()
        action = self.donee.with_user(self.user)._profile_after_register(self.env['res.partner'])
        self.assertEqual((action['res_model'], action['res_id'], action['target']), ('welfare', welfare.id, 'current'))
        # Several donees at once (bulk) keep the plain result
        self.assertIs((self.donee | self.user.partner_id)._profile_after_register(self.env['res.partner']), True)

    def test_next_step_todo_only_for_the_step(self):
        # At HOD Approval the HOD has the step; Revert (Welfare User) is no
        # step of its own and gives the Welfare User no to-do (it is only named
        # on the HOD's, who may revert too)
        welfare = self._welfare()
        self._to_hod(welfare)
        todo = self.env.ref('bn_master_setup.mail_activity_type_next_step')
        activities = welfare.activity_ids.filtered(lambda a: a.activity_type_id == todo)
        self.assertIn(self.hod, activities.user_id)
        hod_group = self.env.ref('bn_welfare.group_welfare_hod')
        self.assertTrue(all(u in hod_group.users for u in activities.user_id), activities.user_id.mapped('name'))
        self.assertNotIn(self.user, activities.user_id)

    def test_program_product_without_taxes(self):
        # The POS adds a product's taxes to the welfare amount: the configured
        # disbursement product may not carry any
        tax = self.env['account.tax'].create({'name': 'T 15%', 'amount': 15, 'type_tax_use': 'sale'})
        product = self.env['product.template'].create({'name': 'Welfare Payout T', 'detailed_type': 'service', 'taxes_id': [(6, 0, tax.ids)]})
        with self.assertRaises(ValidationError):
            self.env.company.welfare_product = 'Welfare Payout T'
        product.taxes_id = False
        self.env.company.welfare_product = 'Welfare Payout T'
        with self.assertRaises(ValidationError):
            product.taxes_id = tax

    def test_bank_line_disbursed_once_bill_fully_paid(self):
        # A bank line's bill: a partial payment leaves the line Delivered, the rest disburses it
        expense = self.env['account.account'].search([('account_type', '=', 'expense'), ('company_id', '=', self.env.company.id)], limit=1)
        self.product.property_account_expense_id = expense
        welfare = self._welfare()
        welfare.sudo().write({'state': 'approve'})  # paid once approved
        line = welfare.welfare_line_ids
        bill = line._create_bill()
        line.state = 'delivered'
        Register = self.env['account.payment.register'].with_context(active_model='account.move', active_ids=bill.ids)
        Register.create({'amount': bill.amount_total / 2}).action_create_payments()
        self.assertEqual(line.state, 'delivered', 'half paid')
        Register.create({}).action_create_payments()
        self.assertEqual(line.state, 'disbursed')


@tagged('post_install', '-at_install')
class TestWelfareAccess(TransactionCase):
    """Welfare applications and lines are changed by Welfare roles only;
    other Internal Users can read them."""

    def test_rights(self):
        base = self.env.ref('base.group_user')
        plain = self.env['res.users'].create({
            'name': 'Wf Plain', 'login': 'wf_plain', 'groups_id': [(6, 0, [base.id])]})
        officer = self.env['res.users'].create({
            'name': 'Wf User', 'login': 'wf_user',
            'groups_id': [(6, 0, [base.id, self.env.ref('bn_welfare.group_bn_welfare_user').id])]})
        for model in ('welfare', 'welfare.line', 'welfare.recurring.line'):
            self.assertTrue(self.env[model].with_user(plain).check_access_rights('read', raise_exception=False))
            self.assertFalse(self.env[model].with_user(plain).check_access_rights('write', raise_exception=False))
            self.assertFalse(self.env[model].with_user(plain).check_access_rights('create', raise_exception=False))
            self.assertTrue(self.env[model].with_user(officer).check_access_rights('create', raise_exception=False))

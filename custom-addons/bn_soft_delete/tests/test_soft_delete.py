import json

from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, tagged, new_test_user


@tagged('post_install', '-at_install')
class TestSoftDelete(TransactionCase):
    """A document of a bn module (here a City of Master Setup) deleted by a
    Manager with remarks: hidden, kept, remarks recorded, restorable."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if 'city' not in cls.env:
            cls.skipTest(cls, 'Master Setup is not installed')
        cls.manager = new_test_user(cls.env, 'sd_manager', groups='base.group_user,bn_master_setup.master_setup_manager_group')
        cls.user = new_test_user(cls.env, 'sd_user', groups='base.group_user,bn_master_setup.master_setup_user_group')
        cls.restorer = new_test_user(cls.env, 'sd_restorer', groups='base.group_user,bn_soft_delete.group_restore_deleted')
        cls.City = cls.env['city']
        cls.city = cls.City.create({'name': 'SD Hyderabad'})
        cls.other = cls.City.create({'name': 'SD Sukkur'})

    def _visible(self, record):
        return record in self.City.search([('id', 'in', (self.city | self.other).ids)])

    def test_manager_deletes_with_remarks(self):
        self.city.with_user(self.manager).bn_soft_delete('  Duplicate of Hyderabad  ')
        self.assertTrue(self.city.exists(), 'kept')
        self.assertFalse(self._visible(self.city), 'hidden')
        self.assertTrue(self._visible(self.other))
        self.assertEqual(self.City.search_count([('id', '=', self.city.id)]), 0)
        self.assertNotIn(self.city.id, [r[0] for r in self.City.name_search('SD Hyderabad')])
        self.assertTrue(self.City.with_context(bn_show_deleted=True).search([('id', '=', self.city.id)]))
        entry = self.env['bn.deleted.record'].search([('res_model', '=', 'city'), ('res_id', '=', self.city.id)])
        self.assertEqual((entry.remarks, entry.deleted_by_id, entry.res_name, entry.restored),
                         ('Duplicate of Hyderabad', self.manager, 'SD Hyderabad', False))
        self.assertIn('Duplicate of Hyderabad', self.city.message_ids[0].body)
        self.assertEqual(self.city.message_ids[0].author_id, self.manager.partner_id)
        with self.assertRaises(UserError):
            self.city.with_user(self.manager).bn_soft_delete('again')

    def test_remarks_required(self):
        for remarks in ('', '   ', False):
            with self.assertRaises(UserError):
                self.city.with_user(self.manager).bn_soft_delete(remarks)
        self.assertTrue(self._visible(self.city))
        self.assertFalse(self.env['bn.deleted.record'].search([('res_model', '=', 'city')]))

    def test_user_without_delete_right(self):
        with self.assertRaises(AccessError):
            self.city.with_user(self.user).bn_soft_delete('not mine to delete')
        self.assertTrue(self._visible(self.city))
        self.assertFalse(self.env['bn.deleted.record'].search([('res_model', '=', 'city')]))

    def test_restore(self):
        self.city.with_user(self.manager).bn_soft_delete('by mistake')
        entry = self.env['bn.deleted.record'].search([('res_model', '=', 'city'), ('res_id', '=', self.city.id)])
        with self.assertRaises(AccessError):
            entry.with_user(self.manager).action_restore()
        entry.with_user(self.restorer).action_restore()
        self.assertTrue(self._visible(self.city))
        self.assertEqual((entry.restored, entry.restored_by_id), (True, self.restorer))
        self.assertIn('Restored', self.city.message_ids[0].body)
        with self.assertRaises(UserError):
            entry.with_user(self.restorer).action_restore()
        # deleted again after the restore: a new entry
        self.city.with_user(self.manager).bn_soft_delete('closed for good')
        self.assertFalse(self._visible(self.city))

    def test_program_deletes_are_untouched(self):
        """What the programs delete themselves is removed, as before."""
        self.other.unlink()
        self.assertFalse(self.other.exists())

    def test_only_bn_documents(self):
        Models = self.env['bn.deleted.record'].get_soft_delete_models()
        self.assertIn('city', Models)
        self.assertNotIn('res.partner', Models)
        self.assertNotIn('bn.deleted.record', Models)
        with self.assertRaises(UserError):
            self.env['res.partner'].create({'name': 'SD Partner'}).bn_soft_delete('no')

    def test_lines_keep_their_rights(self):
        """Lines are removed with their document: Managers get no delete on them."""
        if 'welfare.line' not in self.env:
            self.skipTest('Welfare is not installed')
        welfare_manager = new_test_user(self.env, 'sd_wf_manager', groups='base.group_user,bn_welfare.group_bn_welfare_manager')
        self.assertFalse(self.env['welfare.line'].with_user(welfare_manager).check_access_rights('unlink', raise_exception=False))
        self.assertTrue(self.env['welfare'].with_user(welfare_manager).check_access_rights('unlink', raise_exception=False))


@tagged('post_install', '-at_install')
class TestSoftDeleteRules(TransactionCase):
    """The document's own delete rules still apply, and the trial delete
    that checks them leaves nothing behind."""

    def test_document_rule_applies(self):
        if 'donation.box.request' not in self.env:
            self.skipTest('Donation Box is not installed')
        Request = self.env['donation.box.request']
        approved = Request.create({})
        approved.status = 'approved'
        with self.assertRaisesRegex(UserError, 'approved'):
            approved.bn_soft_delete('should not go')
        self.assertTrue(approved.exists())
        self.assertIn(approved, Request.search([('id', '=', approved.id)]))
        draft = Request.create({})
        messages = draft.message_ids
        draft.bn_soft_delete('entered twice')
        self.assertTrue(draft.exists())
        self.assertFalse(Request.search([('id', '=', draft.id)]))
        self.assertEqual(len(draft.message_ids), len(messages) + 1, 'the trial delete removed nothing')


@tagged('post_install', '-at_install')
class TestSoftDeleteRpc(HttpCase):
    """From the screens, deleting without remarks is refused."""

    def test_plain_delete_refused(self):
        if 'city' not in self.env:
            self.skipTest('Master Setup is not installed')
        city = self.env['city'].create({'name': 'SD RPC City'})
        partner = self.env['res.partner'].create({'name': 'SD RPC Partner'})
        new_test_user(self.env, 'sd_rpc_manager', groups='base.group_user,base.group_partner_manager,bn_master_setup.master_setup_manager_group')
        self.authenticate('sd_rpc_manager', 'sd_rpc_manager')

        def call(model, method, args):
            response = self.url_open('/web/dataset/call_kw/%s/%s' % (model, method), data=json.dumps({
                'jsonrpc': '2.0', 'method': 'call',
                'params': {'model': model, 'method': method, 'args': args, 'kwargs': {}}}),
                headers={'Content-Type': 'application/json'})
            return response.json()

        result = call('city', 'unlink', [city.ids])
        self.assertIn('Remarks are required', result['error']['data']['message'])
        self.assertTrue(city.exists())
        self.assertTrue(call('res.partner', 'unlink', [partner.ids]).get('result'), 'other models as before')
        result = call('city', 'bn_soft_delete', [city.ids, 'via the screens'])
        self.assertTrue(result.get('result'), result.get('error', {}).get('data', {}).get('message'))
        self.assertTrue(city.exists())
        self.assertFalse(self.env['city'].search([('id', '=', city.id)]))


@tagged('post_install', '-at_install')
class TestSoftDeleteLines(TransactionCase):
    """The lines of a document go and come back with it."""

    def setUp(self):
        super().setUp()
        if 'welfare' not in self.env:
            self.skipTest('Welfare is not installed')
        product = self.env['product.product'].create({'name': 'SD Ration', 'list_price': 100})
        product.product_tmpl_id.is_welfare = True
        self.welfare = self.env['welfare'].create({
            'donee_id': self.env['res.partner'].create({'name': 'SD Donee'}).id, 'order_type': 'one_time'})
        self.line = self.env['welfare.line'].create({
            'welfare_id': self.welfare.id, 'product_id': product.id, 'quantity': 1, 'amount': 100,
            'disbursement_category_id': self.env.ref('bn_welfare.disbursement_category_Cash').id,
            'collection_point': 'branch', 'collection_date': '2026-10-01'})

    def test_lines_follow_their_document(self):
        Line = self.env['welfare.line']
        self.welfare.bn_soft_delete('donee withdrew')
        self.assertFalse(Line.search([('id', '=', self.line.id)]), 'the line is hidden with its application')
        Entry = self.env['bn.deleted.record']
        doc_entry = Entry.search([('res_model', '=', 'welfare'), ('res_id', '=', self.welfare.id)])
        line_entry = Entry.search([('res_model', '=', 'welfare.line'), ('res_id', '=', self.line.id)])
        self.assertEqual(line_entry.parent_id, doc_entry)
        self.assertEqual(line_entry.remarks, 'donee withdrew')
        with self.assertRaises(UserError):
            line_entry.action_restore()
        doc_entry.action_restore()
        self.assertTrue(line_entry.restored)
        self.assertTrue(Line.search([('id', '=', self.line.id)]))
        self.assertTrue(self.env['welfare'].search([('id', '=', self.welfare.id)]))


@tagged('post_install', '-at_install')
class TestNotDeletedSql(TransactionCase):
    """The SQL reports leave the deleted documents out too."""

    def test_condition(self):
        from odoo.addons.bn_soft_delete.models.base import not_deleted_sql
        if 'city' not in self.env:
            self.skipTest('Master Setup is not installed')
        cities = self.env['city'].create([{'name': 'SD SQL 1'}, {'name': 'SD SQL 2'}])
        cities[0].bn_soft_delete('test')
        self.env.cr.execute("SELECT id FROM city c WHERE c.id IN %%s AND %s" % not_deleted_sql('city', 'c'),
                            [tuple(cities.ids)])
        self.assertEqual([r[0] for r in self.env.cr.fetchall()], cities[1].ids)

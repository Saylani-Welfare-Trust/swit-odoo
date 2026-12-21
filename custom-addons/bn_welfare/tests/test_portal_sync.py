from types import SimpleNamespace
from unittest.mock import patch

from odoo.addons.bn_master_setup import portal_http
from odoo.addons.bn_welfare.models.welfare import _portal_odoo_id
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestWelfarePortalSync(TransactionCase):
    """Portal sync: odooId sent as text still matches; a document's pictures
    are replaced only once its new pictures have all been downloaded."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.donee = cls.env['res.partner'].create({'name': 'Portal Sync Donee'})
        cls.welfare = cls.env['welfare'].create({'donee_id': cls.donee.id, 'order_type': 'one_time'})

    def test_odoo_id_as_text(self):
        self.assertEqual(_portal_odoo_id({'odooId': '42'}), 42)
        self.assertEqual(_portal_odoo_id({'odooId': 42}), 42)
        self.assertIsNone(_portal_odoo_id({'odooId': 'x'}))
        self.assertIsNone(_portal_odoo_id(None))
        found = self.welfare._find_matching_application([
            {'odooId': str(self.welfare.id), 'department': 'sadqa'},
            {'odooId': str(self.welfare.id), 'department': 'welfare', 'id': 'p1'}])
        self.assertEqual(found['id'], 'p1')

    def test_scheduled_check_matches_text_ids(self):
        Welfare = type(self.welfare)
        self.env.company.write({'welfare_url': 'https://portal.test', 'odoo_auth_key': 'k', 'search_endpoint': '/s'})
        self.welfare.write({'state': 'send_for_inquiry', 'is_synced': True, 'portal_application_id': 'p1'})
        page = [{'odooId': str(self.welfare.id), 'department': 'welfare', 'status': 'pending'}]
        with patch.object(Welfare, '_iter_portal_application_pages', return_value=iter([(1, page)])), \
                patch.object(Welfare, '_apply_portal_application', return_value=('', False)) as apply, \
                patch.object(self.env.cr, 'commit'):
            self.env['welfare']._auto_check_portal_status()
        apply.assert_called_once()

    def _image(self, doc_type, url):
        return self.env['welfare.document.image'].create({
            'welfare_id': self.welfare.id, 'document_type': doc_type, 'source_url': url})

    def test_pictures_kept_when_a_download_fails(self):
        old_frc = self._image('frc', 'https://old/frc.jpg')
        old_form = self._image('application_form', 'https://old/form.jpg')
        self.welfare.write({'frc_urls': 'https://new/frc1.jpg\nhttps://new/frc2.jpg',
                            'application_form_urls': 'https://new/form.jpg'})
        downloads = {'https://new/frc1.jpg': b'1', 'https://new/frc2.jpg': ConnectionError('down'),
                     'https://new/form.jpg': b'form'}
        with patch.object(portal_http, 'download_all', return_value=downloads) as download:
            self.welfare._save_portal_images_to_document_model()
        download.assert_called_once()
        self.assertTrue(old_frc.exists(), 'one FRC picture failed: the saved ones stay')
        self.assertFalse(old_form.exists(), 'the form downloaded: replaced')
        form = self.welfare.document_image_ids.filtered(lambda image: image.document_type == 'application_form')
        self.assertEqual(form.mapped('source_url'), ['https://new/form.jpg'])
        self.assertEqual(form.image_filename, 'form.jpg')

    def test_download_all_in_parallel(self):
        def fake_get(url, timeout):
            class Response:
                content = url.encode()

                def raise_for_status(self):
                    if 'bad' in url:
                        raise ValueError('404')
            return Response()
        with patch('requests.get', side_effect=fake_get):
            result = portal_http.download_all(['https://a', 'https://b', 'https://bad', 'https://a', False])
        self.assertEqual(set(result), {'https://a', 'https://b', 'https://bad'})
        self.assertEqual(result['https://a'], b'https://a')
        self.assertIsInstance(result['https://bad'], ValueError)


@tagged('post_install', '-at_install')
class TestWelfarePortalSearchDeadline(TransactionCase):
    """Check Portal Status button: the portal search stops at its deadline with a warning
    (the scheduled action searches the whole list); the portal's nextCursor is followed."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.write({'welfare_url': 'https://portal.test', 'odoo_auth_key': 'k', 'search_endpoint': '/s'})
        cls.donee = cls.env['res.partner'].create({'name': 'Deadline Donee'})
        cls.welfare = cls.env['welfare'].create({'donee_id': cls.donee.id, 'order_type': 'one_time'})
        cls.welfare.write({'state': 'send_for_inquiry', 'is_synced': True, 'portal_application_id': 'p1'})

    def _other_page(self, start):
        return [{'id': f'x{start + i}', 'odooId': 0, 'department': 'welfare'} for i in range(100)]

    def test_button_stops_at_deadline_with_warning(self):
        from odoo.addons.bn_welfare.models import welfare as welfare_module
        Welfare = type(self.welfare)
        clock = iter(range(0, 10000, 20))  # every clock read moves 20 seconds on
        timeouts = []

        def call(record, endpoint, method='POST', data=None, timeout=None):
            timeouts.append(timeout)
            return self._other_page(len(timeouts) * 100)

        fake_time = SimpleNamespace(monotonic=lambda: next(clock))
        with patch.object(welfare_module, 'time', fake_time), \
                patch.object(Welfare, '_make_sadqa_api_call', call), \
                patch.object(Welfare, '_apply_portal_application') as apply:
            action = self.welfare.action_check_portal_status()
        apply.assert_not_called()
        self.assertEqual(action['params']['type'], 'warning')
        self.assertTrue(action['params']['sticky'])
        self.assertIn('Welfare: Auto Check Portal Status', action['params']['message'])
        self.assertTrue(timeouts and all(t <= welfare_module.PORTAL_API_TIMEOUT for t in timeouts))
        self.assertEqual(self.welfare.state, 'send_for_inquiry')

    def test_button_found_within_deadline_is_applied(self):
        Welfare = type(self.welfare)
        pages = [self._other_page(0),
                 [{'id': 'p1', 'odooId': self.welfare.id, 'department': 'welfare', 'status': 'pending'}]]

        def call(record, endpoint, method='POST', data=None, timeout=None):
            return pages.pop(0)

        with patch.object(Welfare, '_make_sadqa_api_call', call), \
                patch.object(Welfare, '_apply_portal_application', return_value=('applied', False)) as apply:
            action = self.welfare.action_check_portal_status()
        apply.assert_called_once()
        self.assertEqual(apply.call_args[0][0]['id'], 'p1')
        self.assertEqual(action['params']['type'], 'info')

    def test_without_deadline_no_timeout(self):
        """The scheduled action searches with no deadline: not found is not a timeout."""
        Welfare = type(self.welfare)
        with patch.object(Welfare, '_make_sadqa_api_call', return_value=[]):
            self.assertEqual(self.welfare._search_portal_applications(), (None, False))

    def test_next_cursor_followed(self):
        Welfare = type(self.welfare)
        sent = []
        answers = [[],   # the call without paging (first): not the whole list
                   {'data': [{'id': 'a'}], 'nextCursor': 'c2'},
                   {'data': [{'id': 'b'}], 'nextCursor': None}]

        def call(record, endpoint, method='POST', data=None, timeout=None):
            sent.append((data or {}).get('json', {}).get('cursor'))
            return answers.pop(0)

        with patch.object(Welfare, '_make_sadqa_api_call', call):
            pages = list(self.welfare._iter_portal_application_pages())
        self.assertEqual(sent, [None, None, 'c2'], 'short pages still follow the portal cursor')
        self.assertEqual([page for page, _apps in pages], [0, 1, 2])

    def test_whole_list_in_one_call(self):
        """The call without paging answers with the whole list: no page is requested."""
        Welfare = type(self.welfare)
        sent = []
        whole = [{'id': f'w{i}', 'odooId': 0, 'department': 'welfare'} for i in range(250)]

        def call(record, endpoint, method='POST', data=None, timeout=None):
            sent.append(data)
            return {'data': whole}

        with patch.object(Welfare, '_make_sadqa_api_call', call):
            pages = list(self.welfare._iter_portal_application_pages())
        self.assertEqual(sent, [None], 'one call, without a paging body')
        self.assertEqual([(page, len(apps)) for page, apps in pages], [(0, 250)])

    def test_marked_synced_after_pull(self):
        """The application is marked synced on the portal only once the pull is saved."""
        Welfare = type(self.welfare)
        application = {'id': 'p1', 'odooId': self.welfare.id, 'department': 'welfare', 'status': 'pending'}
        order = []
        with patch.object(Welfare, '_search_portal_applications', return_value=(application, False)), \
                patch.object(Welfare, '_apply_portal_application',
                             side_effect=lambda app: order.append('pulled') or (' | pulled', True)), \
                patch.object(Welfare, '_handle_existing_application',
                             side_effect=lambda app: order.append('marked') or {'message': 'synced'}):
            action = self.welfare.action_check_portal_status()
        self.assertEqual(order, ['pulled', 'marked'])
        self.assertIn('synced', action['params']['message'])
        # nothing pulled: not marked synced
        order.clear()
        with patch.object(Welfare, '_search_portal_applications', return_value=(application, False)), \
                patch.object(Welfare, '_apply_portal_application', return_value=(' | none', False)), \
                patch.object(Welfare, '_handle_existing_application') as mark:
            self.welfare.action_check_portal_status()
        mark.assert_not_called()

    def test_scheduled_action_applies_page_by_page(self):
        """Records found on early pages are applied even if a later page fails."""
        Welfare = type(self.welfare)
        other = self.env['welfare'].create({'donee_id': self.donee.id, 'order_type': 'one_time'})
        other.write({'state': 'send_for_inquiry', 'is_synced': True, 'portal_application_id': 'p2'})

        def pages(*args, **kwargs):
            yield 1, [{'odooId': self.welfare.id, 'department': 'welfare'}]
            raise RuntimeError('cron time limit')

        with patch.object(Welfare, '_iter_portal_application_pages', pages), \
                patch.object(Welfare, '_apply_portal_application', return_value=('', False)) as apply, \
                patch.object(self.env.cr, 'commit'):
            with self.assertRaises(RuntimeError):
                self.env['welfare']._auto_check_portal_status()
        apply.assert_called_once()

    def _bulk(self, count):
        records = self.welfare
        for number in range(2, count + 1):
            record = self.env['welfare'].create({'donee_id': self.donee.id, 'order_type': 'one_time'})
            record.write({'state': 'send_for_inquiry', 'is_synced': True, 'portal_application_id': f'p{number}'})
            records |= record
        return records

    def test_bulk_check_searches_the_portal_once(self):
        """One search of the portal's list for every selected application; each result is reported."""
        Welfare = type(self.welfare)
        done, waiting, missing, draft = records = self._bulk(4)
        draft.state = 'draft'
        page = [{'id': 'p1', 'odooId': str(done.id), 'department': 'welfare', 'status': 'inquiry_complete'},
                {'id': 'p2', 'odooId': waiting.id, 'department': 'welfare', 'status': 'inquiry_assigned'},
                {'id': 'x', 'odooId': missing.id, 'department': 'medical', 'status': 'inquiry_complete'},
                {'id': 'p4', 'odooId': draft.id, 'department': 'welfare', 'status': 'inquiry_complete'}]
        with patch.object(Welfare, '_iter_portal_application_pages', return_value=iter([(0, page)])) as search, \
                patch.object(Welfare, '_handle_existing_application', return_value={'message': 'synced'}) as mark, \
                patch.object(self.env.cr, 'commit') as commit:
            action = records.action_bulk_check_portal_status()
        search.assert_called_once()
        mark.assert_called_once()
        commit.assert_called_once()
        self.assertEqual(records.mapped('state'), ['inquiry', 'send_for_inquiry', 'send_for_inquiry', 'draft'])
        message = action['params']['message']
        self.assertIn(f'1 moved to Inquiry: {done.name}.', message)
        self.assertIn(f'1 inquiry not completed yet: {waiting.name}.', message)
        self.assertIn(f'1 not found on the portal: {missing.name}.', message)
        self.assertIn('1 skipped', message)

    def test_bulk_check_one_failure_keeps_the_others(self):
        Welfare = type(self.welfare)
        first, second = records = self._bulk(2)
        page = [{'id': f'p{r.id}', 'odooId': r.id, 'department': 'welfare', 'status': 'inquiry_complete'} for r in records]

        def mark(record, application):
            if record == first:
                raise ConnectionError('down')
            return {'message': 'synced'}

        with patch.object(Welfare, '_iter_portal_application_pages', return_value=iter([(0, page)])), \
                patch.object(Welfare, '_handle_existing_application', mark), \
                patch.object(self.env.cr, 'commit'), \
                self.assertLogs('odoo.addons.bn_welfare.models.welfare', 'ERROR'):
            action = records.action_bulk_check_portal_status()
        self.assertEqual(first.state, 'send_for_inquiry', 'not marked synced on the portal: checked again later')
        self.assertEqual(second.state, 'inquiry')
        self.assertEqual(action['params']['type'], 'warning')

    def test_bulk_check_stops_at_deadline(self):
        """Past the time limit no further record is pulled: it stays for the next click."""
        from odoo.addons.bn_welfare.models import welfare as welfare_module
        Welfare = type(self.welfare)
        first, second = records = self._bulk(2)
        page = [{'id': f'p{r.id}', 'odooId': r.id, 'department': 'welfare', 'status': 'inquiry_complete'} for r in records]
        clock = iter([0, 10, 50])  # the deadline is set at 0, the first record starts at 10, the second would at 50
        with patch.object(welfare_module, 'time', SimpleNamespace(monotonic=lambda: next(clock))), \
                patch.object(Welfare, '_iter_portal_application_pages', return_value=iter([(0, page)])), \
                patch.object(Welfare, '_apply_portal_application', return_value=('', True)) as apply, \
                patch.object(Welfare, '_handle_existing_application', return_value={'message': 'synced'}), \
                patch.object(self.env.cr, 'commit'):
            action = records.action_bulk_check_portal_status()
        apply.assert_called_once()
        self.assertIn(f'1 not checked within 45 seconds, select them and click again: {second.name}.',
                      action['params']['message'])

    def test_bulk_check_needs_a_sent_application(self):
        self.welfare.state = 'draft'
        with self.assertRaises(UserError):
            self.welfare.action_bulk_check_portal_status()

    def test_bulk_check_portal_down(self):
        with patch.object(type(self.welfare), '_iter_portal_application_pages', return_value=iter([])), \
                self.assertRaisesRegex(UserError, 'did not answer'):
            self.welfare.action_bulk_check_portal_status()

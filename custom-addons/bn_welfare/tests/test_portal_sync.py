from types import SimpleNamespace
from unittest.mock import patch

from odoo.addons.bn_master_setup import portal_http
from odoo.addons.bn_welfare.models.welfare import _portal_odoo_id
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

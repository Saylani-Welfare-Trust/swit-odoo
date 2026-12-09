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
                patch.object(Welfare, '_apply_portal_application', return_value='') as apply, \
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

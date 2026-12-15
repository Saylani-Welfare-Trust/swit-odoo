from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPhoneCode(TransactionCase):
    """The Phone Code picker on donors lists and finds countries by code."""

    def test_find_by_code(self):
        pk = self.env.ref('base.pk')
        Country = self.env['res.country'].with_context(bn_phone_code=True)
        for typed in ('92', '+92', ' +92 '):
            self.assertIn(pk.id, [cid for cid, _name in Country.name_search(typed)], typed)
        self.assertIn(pk.id, [cid for cid, _name in Country.name_search('Pakis')])
        self.assertEqual(Country.browse(pk.id).display_name, 'Pakistan (+92)')
        # elsewhere (addresses) the name is unchanged
        self.assertEqual(self.env['res.country'].browse(pk.id).display_name, 'Pakistan')

    def test_all_listed(self):
        listed = self.env['res.country'].with_context(bn_phone_code=True).name_search('', limit=None)
        self.assertEqual(len(listed), self.env['res.country'].search_count([]))

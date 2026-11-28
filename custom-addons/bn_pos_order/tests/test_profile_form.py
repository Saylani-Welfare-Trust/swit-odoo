from lxml import etree

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestProfileForm(TransactionCase):

    def test_profile_opens_without_pos_rights(self):
        # Program staff open a donee's profile from Record Search: its POS
        # Details tab (the person's POS orders) must not stop the form loading
        ref = self.env.ref
        user = self.env['res.users'].create({'name': 'prof', 'login': 'prof_t', 'all_nodes': True, 'groups_id': [
            (6, 0, [ref('base.group_user').id, ref('bn_profile_management.profile_management_user_group').id])]})
        partner = self.env['res.partner'].create({'name': 'Donee T'})
        Partner = self.env['res.partner'].with_user(user)
        view = ref('bn_profile_management.profile_management_view_form')
        arch = etree.fromstring(Partner.get_views([(view.id, 'form')])['views']['form']['arch'])
        names = {n.get('name') for n in arch.iter('field')} & set(Partner._fields)
        self.assertNotIn('custom_pos_order_line_ids', names)
        spec = {f: ({'fields': {'display_name': {}}} if Partner._fields[f].relational else {}) for f in names}
        self.env.invalidate_all()
        Partner.browse(partner.id).web_read(spec)

from lxml import etree

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestUserFormScope(TransactionCase):

    def test_branch_site_fields_in_one_section(self):
        """The user form shows the Branches / Sites settings and everything
        they give (scope, warehouses, locations, operation types, Donation Box
        cities) together in one section."""
        arch = self.env['res.users'].get_view(self.env.ref('base.view_users_form').id)['arch']
        group = etree.fromstring(arch).xpath("//group[@name='node_access']")
        self.assertEqual(len(group), 1)
        names = group[0].xpath('.//field/@name')
        for name in ('all_nodes', 'all_nodes_by_role', 'allowed_node_ids', 'allowed_product_category_ids',
                     'scope_node_display_ids', 'scope_warehouse_display_ids', 'scope_location_display_ids',
                     'scope_picking_type_display_ids', 'city_access_ids'):
            self.assertIn(name, names)

from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from .test_nodes import LivestockCase

G = 'bn_livestock_slaugther.livestock_slaugther_%s_group'


@tagged('post_install', '-at_install')
class TestLivestockStockReport(LivestockCase):
    """Livestock > Reporting > Livestock Stock: the animals on hand in the
    locations of the user's own Branches / Sites."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        Template = env['product.template']
        cls.goat = Template.create({'name': 'LS Report Goat', 'type': 'product', 'is_livestock': True}).product_variant_id
        cls.mutton = Template.create({'name': 'LS Report Mutton', 'type': 'product'}).product_variant_id
        Quant = env['stock.quant']
        Quant._update_available_quantity(cls.goat, cls.wh_karachi.lot_stock_id, 5)
        Quant._update_available_quantity(cls.goat, cls.wh_lahore.lot_stock_id, 3)
        Quant._update_available_quantity(cls.mutton, cls.wh_karachi.lot_stock_id, 7)
        Quant._update_available_quantity(cls.goat, env.ref('stock.stock_location_customers'), 2)
        # a city gives every branch under it: Karachi > Gulshan > LN WH Karachi
        cls.karachi_user = cls._user('ls_report_karachi', 'menu', 'user', allowed_node_ids=[(6, 0, [cls.karachi.id])])
        cls.auditor = cls._user('ls_report_audit', 'menu', 'audit', all_nodes=True)
        cls.employee = cls._user('ls_report_none', allowed_node_ids=[(6, 0, [cls.karachi.id])])
        cls.action = env.ref('bn_livestock_slaugther.livestock_stock_report_action')

    @classmethod
    def _user(cls, login, *tiers, extra_groups=(), **vals):
        env = cls.env
        groups = [env.ref('base.group_user')] + [env.ref(G % t) for t in tiers] + [env.ref(g) for g in extra_groups]
        return env['res.users'].with_context(no_reset_password=True).create(dict({
            'name': login, 'login': login,
            'allowed_product_category_ids': [(6, 0, [env.ref('product.product_category_all').id])],
            'groups_id': [(6, 0, [group.id for group in groups])],
        }, **vals))

    def _report(self, user):
        domain = safe_eval(self.action.domain) + [('product_id', 'in', (self.goat | self.mutton).ids)]
        return self.env['stock.quant'].with_user(user).search(domain)

    def test_user_sees_own_branches(self):
        quants = self._report(self.karachi_user)
        self.assertEqual(quants.location_id, self.wh_karachi.lot_stock_id, "never Lahore's stock")
        self.assertEqual(quants.product_id, self.goat, "livestock only, not the meat")
        self.assertEqual(sum(quants.mapped('quantity')), 5)
        # the columns of the list read with the user's rights
        values = quants.with_user(self.karachi_user).read(
            ['product_id', 'location_id', 'warehouse_id', 'quantity', 'available_quantity'])
        self.assertEqual(values[0]['warehouse_id'][0], self.wh_karachi.id)

    def test_national_sees_every_branch(self):
        quants = self._report(self.auditor)
        self.assertEqual(quants.location_id, self.wh_karachi.lot_stock_id | self.wh_lahore.lot_stock_id,
                         "every branch, never the customers' location")
        self.assertEqual(sum(quants.mapped('quantity')), 8)
        self.assertTrue(self._user('ls_report_audit_role', 'menu', 'audit').all_nodes,
                        "Livestock Audit alone is national: All Branches / Sites from the role")

    def test_unrestricted_user_keeps_to_assigned_branch(self):
        """Settings administrators and Unrestricted Custom Access see every quant
        (their record rules): the report still shows only their assigned branch."""
        for xmlid in ('base.group_system', 'bn_stock_location.stock_scope_unrestricted_group'):
            user = self._user('ls_report_' + xmlid, 'menu', 'user', extra_groups=[xmlid])
            self.assertTrue(user.all_nodes, "%s: All Branches / Sites from the role" % xmlid)
            # unticked by hand, one branch given
            user.write({'all_nodes': False, 'allowed_node_ids': [(6, 0, [self.karachi.id])]})
            everything = self.env['stock.quant'].with_user(user).search([('product_id', '=', self.goat.id)])
            self.assertIn(self.wh_lahore.lot_stock_id, everything.location_id, "%s: the rules show it all" % xmlid)
            self.assertEqual(self._report(user).location_id, self.wh_karachi.lot_stock_id, xmlid)

    def test_scope_follows_the_user(self):
        self.karachi_user.allowed_node_ids = [(6, 0, [self.lahore.id])]
        self.assertEqual(self._report(self.karachi_user).location_id, self.wh_lahore.lot_stock_id)

    def test_menu_and_views(self):
        Menu = self.env['ir.ui.menu']
        menu = self.env.ref('bn_livestock_slaugther.livestock_stock_report_menu')
        for user, shown in ((self.karachi_user, True), (self.auditor, True), (self.employee, False)):
            self.assertEqual(bool(Menu.with_user(user).search([('id', '=', menu.id)])), shown, user.login)
        views = self.env['stock.quant'].with_user(self.karachi_user).get_views(
            [(view.view_id.id, view.view_mode) for view in self.action.view_ids]
            + [(self.action.search_view_id.id, 'search')])['views']
        self.assertEqual(set(views), {'tree', 'pivot', 'graph', 'search'})

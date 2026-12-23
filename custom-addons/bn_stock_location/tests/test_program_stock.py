import importlib.util
import os

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestProgramStock(TransactionCase):
    """The Warehouse / Source Location choices of program documents: the
    warehouses of the user's Branches / Sites (every one for national users and
    administrators); nothing is stored on res.users."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        plan = env['account.analytic.plan'].search([('name', '=', 'Location')], limit=1) \
            or env['account.analytic.plan'].create({'name': 'Location'})
        cls.branch = env['account.analytic.account'].create({'name': 'PS Branch', 'plan_id': plan.id})
        cls.far = env['account.analytic.account'].create({'name': 'PS Far', 'plan_id': plan.id})
        cls.wh = env['stock.warehouse'].create({'name': 'PS WH', 'code': 'PSW', 'node_id': cls.branch.id})
        cls.far_wh = env['stock.warehouse'].create({'name': 'PS Far WH', 'code': 'PSF', 'node_id': cls.far.id})
        cls.shelf = env['stock.location'].create({'name': 'PS Shelf', 'location_id': cls.wh.lot_stock_id.id})
        cls.bin = env['stock.location'].create({'name': 'PS Bin', 'location_id': cls.shelf.id})
        cls.user = env['res.users'].with_context(no_reset_password=True).create({
            'name': 'ps_user', 'login': 'ps_user', 'allowed_node_ids': [(6, 0, cls.branch.ids)],
            'groups_id': [(6, 0, [env.ref('base.group_user').id, env.ref('stock.group_stock_user').id])]})
        cls.Mixin = env['bn.program.location.mixin']

    def test_nothing_on_the_user(self):
        names = ['program_warehouse_ids', 'program_location_ids',
                 'program_default_warehouse_id', 'program_default_location_id']
        for name in names:
            self.assertNotIn(name, self.env['res.users']._fields)
        self.assertFalse(self.env['ir.model.fields'].search([('model', '=', 'res.users'), ('name', 'in', names)]))

    def test_choices_from_the_branches(self):
        warehouses = self.Mixin._bn_user_warehouses(self.user)
        self.assertIn(self.wh, warehouses)
        self.assertNotIn(self.far_wh, warehouses, 'another Branch / Site')
        locations = self.Mixin._bn_user_locations(self.user, self.wh)
        self.assertIn(self.wh.lot_stock_id, locations)
        self.assertIn(self.bin, locations, 'sub-locations too')
        self.assertFalse(self.Mixin._bn_user_locations(self.user, self.far_wh))
        self.user.allowed_node_ids = self.branch | self.far
        self.assertIn(self.far_wh, self.Mixin._bn_user_warehouses(self.user), 'follows the Branches / Sites')

    def test_national_user_and_administrator_choose_any(self):
        self.user.all_nodes = True
        self.assertIn(self.far_wh, self.Mixin._bn_user_warehouses(self.user))
        admin = self.env.ref('base.user_admin')
        self.assertIn(self.far_wh, self.Mixin._bn_user_warehouses(admin))
        self.assertIn(self.bin, self.Mixin._bn_user_locations(admin, self.wh))

    def test_migration_drops_the_lists(self):
        cr = self.env.cr
        cr.execute('CREATE TABLE IF NOT EXISTS res_users_program_warehouse_rel (res_users_id int, stock_warehouse_id int)')
        cr.execute('ALTER TABLE res_users ADD COLUMN IF NOT EXISTS program_default_warehouse_id int')
        path = os.path.join(os.path.dirname(__file__), '..', 'migrations', '17.0.2.4.1', 'post-migrate.py')
        spec = importlib.util.spec_from_file_location('bn_program_stock_drop', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(cr, '17.0.2.4.0')
        cr.execute("SELECT 1 FROM information_schema.tables WHERE table_name = 'res_users_program_warehouse_rel'")
        self.assertFalse(cr.fetchall())
        cr.execute("SELECT 1 FROM information_schema.columns WHERE table_name = 'res_users' "
                   "AND column_name = 'program_default_warehouse_id'")
        self.assertFalse(cr.fetchall())

    def test_user_form_with_another_company_switched_off(self):
        """A user of two companies, with only one switched on, opens a user
        form: the other company's warehouses and locations are not shown
        (reading them was refused: "no read access to Inventory Locations")."""
        other = self.env['res.company'].create({'name': 'PS Other Co'})
        other_wh = self.env['stock.warehouse'].sudo().search([('company_id', '=', other.id)], limit=1) \
            or self.env['stock.warehouse'].sudo().create({'name': 'PS Other WH', 'code': 'PSO', 'company_id': other.id})
        main = self.env.company
        self.user.write({'company_ids': [(6, 0, (main | other).ids)], 'company_id': main.id, 'all_nodes': True,
                         'groups_id': [(4, self.env.ref('base.group_erp_manager').id)]})
        self.assertIn(other_wh, self.user.scope_warehouse_ids, 'the record rules still list every company')
        spec = {name: {'fields': {'display_name': {}}} for name in (
            'scope_node_display_ids', 'scope_warehouse_display_ids', 'scope_location_display_ids',
            'scope_picking_type_display_ids')}
        as_user = self.env['res.users'].with_user(self.user).with_context(allowed_company_ids=main.ids)
        values = as_user.browse(self.user.id).web_read(spec)[0]
        shown = {w['id'] for w in values['scope_warehouse_display_ids']}
        self.assertIn(self.wh.id, shown)
        self.assertNotIn(other_wh.id, shown)
        self.assertNotIn(other_wh.lot_stock_id.id, {loc['id'] for loc in values['scope_location_display_ids']})
        # both companies switched on: both shown
        both = self.env['res.users'].with_user(self.user).with_context(allowed_company_ids=(main | other).ids)
        values = both.browse(self.user.id).web_read(spec)[0]
        self.assertIn(other_wh.id, {w['id'] for w in values['scope_warehouse_display_ids']})
        # the form uses the display fields
        arch = self.env['res.users'].get_view(self.env.ref('base.view_users_form').id, 'form')['arch']
        self.assertIn('scope_location_display_ids', arch)
        self.assertNotIn('name="scope_location_ids"', arch)

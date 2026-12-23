import importlib.util
import os

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestProgramStock(TransactionCase):
    """Each user's own Allowed Warehouses / Source Locations (Program Stock),
    independent of their Branches / Sites: the choices of program documents."""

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
        cls.shelf = env['stock.location'].create({'name': 'PS Shelf', 'location_id': cls.far_wh.lot_stock_id.id})
        cls.bin = env['stock.location'].create({'name': 'PS Bin', 'location_id': cls.shelf.id})
        cls.user = env['res.users'].with_context(no_reset_password=True).create({
            'name': 'ps_user', 'login': 'ps_user', 'allowed_node_ids': [(6, 0, cls.branch.ids)],
            'groups_id': [(6, 0, [env.ref('base.group_user').id, env.ref('stock.group_stock_user').id])]})

    def test_empty_lists_give_nothing(self):
        self.assertFalse(self.user._program_warehouses())
        self.assertFalse(self.user._program_locations(self.wh), 'not from the Branch / Site')

    def test_lists_independent_of_branches(self):
        self.user.program_warehouse_ids = self.far_wh
        self.assertEqual(self.user._program_warehouses(), self.far_wh)
        locations = self.user._program_locations(self.far_wh)
        self.assertIn(self.far_wh.lot_stock_id, locations, 'no location listed: all of the warehouse')
        self.assertIn(self.bin, locations)
        self.assertFalse(self.user._program_locations(self.wh), 'their own branch warehouse is not listed')
        self.user.program_location_ids = self.shelf
        self.assertEqual(self.user._program_locations(self.far_wh), self.shelf | self.bin, 'sub-locations too')
        self.assertEqual(self.user._program_all_locations(), self.shelf | self.bin)

    def test_listed_warehouse_is_seen(self):
        """The record rules let the user see what they were given."""
        self.user.program_warehouse_ids = self.far_wh
        self.user.program_location_ids = self.shelf
        Warehouse = self.env['stock.warehouse'].with_user(self.user)
        self.assertIn(self.far_wh, Warehouse.search([]))
        self.assertIn(self.wh, Warehouse.search([]), 'their Branch / Site still')
        Location = self.env['stock.location'].with_user(self.user)
        self.assertIn(self.bin, Location.search([('usage', '=', 'internal')]))
        self.user.program_warehouse_ids = False
        self.user.program_location_ids = False
        self.assertNotIn(self.far_wh, self.env['stock.warehouse'].with_user(self.user).search([]))

    def test_administrator_chooses_any(self):
        admin = self.env.ref('base.user_admin')
        self.assertIn(self.far_wh, admin._program_warehouses())
        self.assertIn(self.bin, admin._program_locations(self.far_wh))

    def test_constraints(self):
        with self.assertRaises(ValidationError):
            self.user.write({'program_warehouse_ids': [(6, 0, self.wh.ids)],
                             'program_default_warehouse_id': self.far_wh.id})
        with self.assertRaises(ValidationError):
            self.user.write({'program_warehouse_ids': [(6, 0, self.wh.ids)],
                             'program_location_ids': [(6, 0, self.shelf.ids)]})
        with self.assertRaises(ValidationError):
            self.user.write({'program_warehouse_ids': [(6, 0, self.far_wh.ids)],
                             'program_location_ids': [(6, 0, self.shelf.ids)],
                             'program_default_location_id': self.far_wh.lot_stock_id.id})
        self.user.write({'program_warehouse_ids': [(6, 0, self.far_wh.ids)],
                         'program_location_ids': [(6, 0, self.shelf.ids)],
                         'program_default_warehouse_id': self.far_wh.id,
                         'program_default_location_id': self.bin.id})

    def test_migration_fills_the_lists_from_the_branches(self):
        path = os.path.join(os.path.dirname(__file__), '..', 'migrations', '17.0.2.4.0', 'end-migrate.py')
        spec = importlib.util.spec_from_file_location('bn_program_stock_end_migrate', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.branch.default_warehouse_id = self.wh
        module.migrate(self.env.cr, '17.0.2.3.14')
        self.user.invalidate_recordset()
        self.assertEqual(self.user.program_warehouse_ids, self.wh)
        self.assertEqual(self.user.program_default_warehouse_id, self.wh)
        self.assertFalse(self.user.program_location_ids, 'all locations of the warehouse')
        # run again: a list set by hand is kept
        self.user.write({'program_warehouse_ids': [(6, 0, self.far_wh.ids)], 'program_default_warehouse_id': False})
        module.migrate(self.env.cr, '17.0.2.3.14')
        self.user.invalidate_recordset()
        self.assertEqual(self.user.program_warehouse_ids, self.far_wh)

    def test_user_form_with_another_company(self):
        """An All Branches / Sites user outside a company opens their user form:
        that company's warehouses and locations are not in their scope fields."""
        other = self.env['res.company'].create({'name': 'PS Other Co'})
        other_wh = self.env['stock.warehouse'].with_company(other).search([('company_id', '=', other.id)], limit=1) \
            or self.env['stock.warehouse'].with_company(other).create({'name': 'PS Other WH', 'code': 'PSO', 'company_id': other.id})
        self.user.write({'all_nodes': True})
        self.assertNotIn(other_wh, self.user.scope_warehouse_ids)
        self.assertNotIn(other_wh, self.user.node_warehouse_ids)
        self.assertNotIn(other_wh.lot_stock_id, self.user.scope_location_ids)
        spec = {name: {'fields': {'display_name': {}}} for name in (
            'scope_location_ids', 'scope_warehouse_ids', 'node_picking_type_ids', 'program_warehouse_ids')}
        self.env['res.users'].with_user(self.user).browse(self.user.id).web_read(spec)

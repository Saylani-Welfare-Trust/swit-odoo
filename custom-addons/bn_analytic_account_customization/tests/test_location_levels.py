from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestLocationLevels(TransactionCase):
    """City > Zone > Branch on analytic accounts and employees; products carry
    their analytic account."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        LO = cls.env['location.option']
        cls.opt = {n: LO.create({'name': n}) for n in ('City', 'Zone', 'Branch')}
        cls.plan = cls.env['account.analytic.plan'].create({'name': 'Locations'})
        cls.city = cls._account('City K', 'City')
        cls.city2 = cls._account('City L', 'City')
        cls.zone = cls._account('Zone 1', 'Zone', cls.city)
        cls.branch = cls._account('Branch 1', 'Branch', cls.zone)

    @classmethod
    def _account(cls, name, level, parent=None):
        return cls.env['account.analytic.account'].create({
            'name': name, 'plan_id': cls.plan.id, 'location_option_id': cls.opt[level].id,
            'parent_id': parent.id if parent else False})

    def test_levels(self):
        self.assertEqual((self.branch.zone_id, self.branch.city_id), (self.zone, self.city))
        self.assertEqual((self.zone.zone_id, self.zone.city_id), (self.zone, self.city))
        self.assertFalse(self.city.zone_id)
        direct = self._account('Branch 2', 'Branch', self.city)
        self.assertFalse(direct.zone_id)
        self.assertEqual(direct.city_id, self.city)

    def test_moving_a_zone_moves_its_branches(self):
        self.zone.parent_id = self.city2
        self.assertEqual(self.branch.city_id, self.city2)

    def test_wrong_parent_refused(self):
        with self.assertRaises(ValidationError):
            self._account('Zone under branch', 'Zone', self.branch)
        with self.assertRaises(ValidationError):
            self._account('Branch under branch', 'Branch', self.branch)

    def test_employee_levels(self):
        employee = self.env['hr.employee'].create({
            'name': 'Levels', 'cnic_no': '42101-0000009-1', 'analytic_account_id': self.branch.id})
        self.assertEqual((employee.zone_id, employee.city_id), (self.zone, self.city))
        self.env.flush_all()
        public = self.env['hr.employee.public'].browse(employee.id)
        self.assertEqual(public.city_id, self.city)

    def test_product_analytic_account(self):
        template = self.env['product.template'].create({'name': 'Zakat', 'analytic_account_id': self.branch.id})
        self.assertEqual(template.product_variant_id.analytic_account_id, self.branch)
        self.assertEqual(self.branch.product_template_count, 1)
        action = self.branch.action_view_products()
        self.assertEqual(self.env['product.template'].search(action['domain']), template)
        template.product_variant_id.analytic_account_id = self.zone
        self.assertEqual(template.analytic_account_id, self.zone)
        Account = self.env['account.analytic.account']
        self.assertNotIn('product_ids', Account._fields)
        self.assertNotIn('product_template_ids', Account._fields)


@tagged('post_install', '-at_install')
class TestLocationTreeWithoutOptions(TransactionCase):
    """The Location tree (Pakistan > Province > City > Zone > Branch / Site)
    without Location Options: the account two levels under the top one is the
    City, and everything under it has that City."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Plan = cls.env['account.analytic.plan']
        cls.plan = Plan.search([('name', '=', 'Location')], limit=1) or Plan.create({'name': 'Location'})
        Account = cls.env['account.analytic.account']
        new = lambda name, parent=None: Account.create({'name': name, 'plan_id': cls.plan.id,
                                                        'parent_id': parent.id if parent else False})
        cls.country = new('Pakistan T')
        cls.province = new('Sindh T', cls.country)
        cls.city = new('Karachi T', cls.province)
        cls.zone = new('Zone T', cls.city)
        cls.branch = new('Gulshan T', cls.zone)
        cls.direct = new('Saddar T', cls.city)

    def test_city_from_the_tree(self):
        self.assertEqual(self.city.city_id, self.city)
        self.assertEqual(self.branch.city_id, self.city)
        self.assertEqual(self.direct.city_id, self.city)
        self.assertFalse(self.province.city_id)
        self.assertFalse(self.country.city_id)

    def test_other_plans_unaffected(self):
        other = self.env['account.analytic.plan'].create({'name': 'Segment T'})
        Account = self.env['account.analytic.account']
        top = Account.create({'name': 'S1', 'plan_id': other.id})
        mid = Account.create({'name': 'S2', 'plan_id': other.id, 'parent_id': top.id})
        low = Account.create({'name': 'S3', 'plan_id': other.id, 'parent_id': mid.id})
        self.assertFalse(low.city_id)


@tagged('post_install', '-at_install')
class TestLocationLevelField(TransactionCase):
    """Location Level: from the Location Option, else from the place in the
    Location tree (Pakistan > Province > City > Branch / Site), so pickers that
    filter on it list Cities and Branches set up without a Location Option."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        plan = cls.env['account.analytic.plan'].search([('name', '=', 'Location')], limit=1) or \
            cls.env['account.analytic.plan'].create({'name': 'Location'})
        Account = cls.env['account.analytic.account']
        cls.country = Account.create({'name': 'Country T', 'plan_id': plan.id})
        cls.province = Account.create({'name': 'Province T', 'plan_id': plan.id, 'parent_id': cls.country.id})
        cls.city = Account.create({'name': 'City T', 'plan_id': plan.id, 'parent_id': cls.province.id})
        cls.branch = Account.create({'name': 'Branch T', 'plan_id': plan.id, 'parent_id': cls.city.id})

    def test_levels_from_the_tree(self):
        self.assertEqual(
            (self.country + self.province + self.city + self.branch).mapped('location_level'),
            ['country', 'province', 'city', 'branch'])
        self.assertFalse(self.city.location_option_id)

    def test_city_pickers_find_tree_cities(self):
        Account = self.env['account.analytic.account']
        self.assertIn(self.city, Account.search([('location_level', '=', 'city')]))
        self.assertIn(self.branch, Account.search([('location_level', '=', 'branch')]))
        self.assertNotIn(self.province, Account.search([('location_level', 'in', ('city', 'zone', 'branch'))]))

    def test_option_wins_and_moves_follow(self):
        option = self.env['location.option'].search([('name', '=', 'Zone')], limit=1) or \
            self.env['location.option'].create({'name': 'Zone'})
        zone = self.env['account.analytic.account'].create({
            'name': 'Zone T', 'plan_id': self.city.plan_id.id, 'parent_id': self.city.id,
            'location_option_id': option.id})
        self.assertEqual(zone.location_level, 'zone')
        self.branch.parent_id = zone
        self.assertEqual(self.branch.location_level, 'branch')
        self.assertEqual(self.branch.zone_id, zone)

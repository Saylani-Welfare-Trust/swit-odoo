from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMaterialRequestBranchAccess(TransactionCase):
    """A request of another Branch / Site is closed to a branch user, even to
    the requester's HOD and to a user with an Audit Trail role."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        plan = env['account.analytic.plan'].search([('name', '=', 'Location')], limit=1) \
            or env['account.analytic.plan'].create({'name': 'Location'})
        Account = env['account.analytic.account']
        cls.ours = Account.create({'name': 'MRA Gulshan', 'plan_id': plan.id})
        cls.numaish = Account.create({'name': 'MRA Saylani Medical - Numaish', 'plan_id': plan.id})
        groups = [env.ref('base.group_user').id, env.ref('bn_material_request.menu_group_user').id]
        Users = env['res.users'].with_context(no_reset_password=True)
        cls.requester = Users.create({'name': 'MRA Requester', 'login': 'mra_requester',
                                      'groups_id': [(6, 0, groups)], 'all_nodes': True})
        cls.hod = Users.create({'name': 'MRA HOD', 'login': 'mra_hod', 'groups_id': [(6, 0, groups)],
                                'allowed_node_ids': [(6, 0, cls.ours.ids)]})
        hod_employee = env['hr.employee'].create({'name': 'MRA HOD', 'user_id': cls.hod.id})
        department = env['hr.department'].create({'name': 'MRA Food and Medical', 'manager_id': hod_employee.id})
        env['hr.employee'].create({'name': 'MRA Requester', 'user_id': cls.requester.id,
                                   'department_id': department.id})
        cls.request = env['material.request'].with_user(cls.requester).create({'node_id': cls.numaish.id})
        cls.request_ours = env['material.request'].with_user(cls.requester).create({'node_id': cls.ours.id})

    def _assert_closed(self, user):
        Request = self.env['material.request'].with_user(user)
        self.assertFalse(Request.search([('id', '=', self.request.id)]))
        with self.assertRaises(AccessError):
            self.request.with_user(user).check_access_rule('write')

    def test_hod_of_another_branch(self):
        self.assertEqual(self.request.department_id.manager_id.user_id, self.hod)
        self._assert_closed(self.hod)
        self.assertTrue(self.env['material.request'].with_user(self.hod).search([('id', '=', self.request_ours.id)]),
                        "their own Branch / Site stays open to the HOD")

    def test_audit_trail_role_gives_no_other_branch(self):
        group = self.env.ref('bn_audit_trail.group_audit_trail_user', raise_if_not_found=False)
        if not group:
            self.skipTest('bn_audit_trail not installed')
        self.hod.write({'groups_id': [(4, group.id)]})
        self.assertFalse(self.hod.all_nodes)
        self._assert_closed(self.hod)

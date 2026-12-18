from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestPurchaseOrderFormRoles(TransactionCase):
    """Roles that read purchase orders without Accounting or Purchase rights
    (stock reporting, medical manager, dashboards) open the order: its lines'
    bills are not on their form and the comparative count reads as the system."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        vendor = cls.env['res.partner'].create({'name': 'PO Role Vendor'})
        product = cls.env['product.product'].create({'name': 'PO Role Item', 'detailed_type': 'consu'})
        requisition = cls.env['purchase.requisition'].create({'line_ids': [(0, 0, {
            'product_id': product.id, 'product_qty': 2, 'product_uom_id': product.uom_id.id})]})
        cls.orders = cls.env['purchase.order'].create([{
            'partner_id': vendor.id, 'requisition_id': requisition.id,
            'order_line': [(0, 0, {'product_id': product.id, 'product_qty': 2, 'price_unit': 10})]}
            for _i in range(2)])

    def _form_fields(self, user):
        arch = self.env['purchase.order'].with_user(user).get_views([(False, 'form')])['views']['form']['arch']
        return arch

    def test_reporting_role_opens_the_order(self):
        # a role that only reads orders (like Stock Reporting or Medical Manager)
        reader = self.env['res.groups'].create({'name': 'PO Reader T'})
        for model in ('purchase.order', 'purchase.order.line'):
            self.env['ir.model.access'].create({'name': 'po reader %s' % model, 'group_id': reader.id,
                                                'model_id': self.env['ir.model']._get(model).id, 'perm_read': True})
        user = new_test_user(self.env, 'po_role_rep', groups='base.group_user')
        user.write({'groups_id': [(4, reader.id)], 'all_nodes': True} if 'all_nodes' in user._fields
                   else {'groups_id': [(4, reader.id)]})
        self.assertFalse(self.env['account.move.line'].with_user(user).check_access_rights('read', raise_exception=False))
        self.assertNotIn('invoice_lines', self._form_fields(user))
        order = self.orders[0].with_user(user)
        self.env.invalidate_all()
        self.assertEqual(order.comparative_count, 1)
        order.read(['name', 'order_line', 'comparative_count'])

    def test_purchase_user_keeps_the_bills(self):
        user = new_test_user(self.env, 'po_role_buyer', groups='base.group_user,purchase.group_purchase_user')
        self.assertIn('invoice_lines', self._form_fields(user))

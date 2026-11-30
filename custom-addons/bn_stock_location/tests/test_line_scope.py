from odoo.tests import tagged

from .test_node_access import NodeFixture

# line model -> its link to the document whose Branch / Site it follows
NODE_LINES = {
    'advance.donation.lines': 'advance_donation_id',
    'advance.donation.disbursement.line': 'advance_donation_id',
    'advance.donation.slip.usage': 'advance_donation_id',
    'branch.kitchen.request.line': 'branch_kitchen_request_id',
    'daily.branch.kitchen.request.line': 'branch_kitchen_request_id',
    'direct.deposit.line': 'direct_deposit_id',
    'donation.box.request.line': 'donation_box_request_id',
    'donation.home.service.line': 'donation_home_service_id',
    'distribution.center.line': 'distribution_center_id',
    'livestock.cutting.material.line': 'livestock_cutting_material_id',
    'livestock.requisition.line': 'livestock_requisition_id',
    'medical.equipment.line': 'medical_equipment_id',
    'qurbani.order.line': 'qurbani_order_id',
    'qurbani.cow.slaughter.line': 'qurbani_cow_slaughter_id',
    **{'monthly.planning.%s' % t: 'monthly_planning_id'
       for t in ('food', 'kitchen', 'livestock', 'madaris', 'meat', 'medical', 'ration')},
}


@tagged('post_install', '-at_install')
class TestLineScope(NodeFixture):
    """The lines of a document are seen by the users of its Branch / Site only,
    as the document itself: no list, report or export of lines shows another
    branch's lines."""

    def test_every_line_rule_is_active(self):
        Rule = self.env['ir.rule']
        for model, link in NODE_LINES.items():
            if model not in self.env:
                continue
            branch = str(Rule.with_user(self.branch_user)._compute_domain(model, 'read'))
            self.assertIn('%s.node_id' % link, branch, model)
            national = Rule.with_user(self.national)._compute_domain(model, 'read')
            self.assertNotIn('%s.node_id' % link, str(national), '%s: national users see all' % model)

    def test_pos_lines_cash_and_slips(self):
        env = self.env
        pos_group = env.ref('point_of_sale.group_pos_user')
        (self.branch_user | self.national).groups_id = [(4, pos_group.id)]
        journal = env['account.journal'].create({'name': 'NA Cash', 'code': 'NACJ', 'type': 'cash'})
        product = env['product.product'].create({'name': 'NA Donation', 'available_in_pos': True, 'taxes_id': [(5,)]})
        orders, sessions = {}, {}
        for name, warehouse in (('gulshan', self.wh_gulshan), ('lahore', self.wh_lahore)):
            # a cash method belongs to one POS
            method = env['pos.payment.method'].create({'name': 'NA Cash %s' % name, 'journal_id': env['account.journal'].create(
                {'name': 'NA Cash %s' % name, 'code': 'NA%s' % name[:3].upper(), 'type': 'cash'}).id})
            config = env['pos.config'].create({'name': 'NA %s' % name, 'payment_method_ids': [(6, 0, method.ids)],
                                               'warehouse_id': warehouse.id,
                                               'picking_type_id': warehouse.pos_type_id.id or warehouse.out_type_id.id})
            session = sessions[name] = env['pos.session'].create({'config_id': config.id, 'user_id': env.uid})
            orders[name] = env['pos.order'].create({
                'session_id': session.id, 'amount_tax': 0, 'amount_total': 10, 'amount_paid': 0, 'amount_return': 0,
                'lines': [(0, 0, {'product_id': product.id, 'qty': 1, 'price_unit': 10,
                                  'price_subtotal': 10, 'price_subtotal_incl': 10})]})
            env['account.bank.statement.line'].create({'journal_id': journal.id, 'amount': 5, 'payment_ref': 'NA in %s' % name,
                                                        'pos_session_id': session.id})
        env['account.bank.statement.line'].create({'journal_id': journal.id, 'amount': 7, 'payment_ref': 'NA bank line'})
        Line = env['pos.order.line'].with_user(self.branch_user)
        ours = (orders['gulshan'] | orders['lahore']).lines
        self.assertEqual(Line.search([('id', 'in', ours.ids)]), orders['gulshan'].lines)
        self.assertEqual(env['pos.order.line'].with_user(self.national).search([('id', 'in', ours.ids)]), ours)
        # a branch accountant: the POS cash in / out of another branch's session
        # is not seen; the other statement lines are, as before
        self.branch_user.groups_id = [(4, env.ref('account.group_account_invoice').id)]
        lines = env['account.bank.statement.line'].with_user(self.branch_user).search([('payment_ref', 'like', 'NA ')])
        self.assertEqual(sorted(lines.mapped('payment_ref')), ['NA bank line', 'NA in gulshan'])

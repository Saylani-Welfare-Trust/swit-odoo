from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMaterialRequestShortage(TransactionCase):
    """An approved request transfers what its source location has; the rest is
    a shortage, shown and bought on a Purchase Request the purchaser makes
    (none is made by itself). The PR's lines follow its Material Requests."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.source = cls.warehouse.lot_stock_id
        cls.dest = cls.env['stock.location'].create({
            'name': 'MR Department Store', 'usage': 'internal', 'location_id': cls.warehouse.view_location_id.id})
        cls.rice = cls.env['product.product'].create({'name': 'MR Shortage Rice', 'detailed_type': 'product'})
        cls.oil = cls.env['product.product'].create({'name': 'MR Shortage Oil', 'detailed_type': 'product'})
        cls.env['stock.quant']._update_available_quantity(cls.rice, cls.source, 4)
        cls.env['stock.quant']._update_available_quantity(cls.oil, cls.source, 10)

    def _request(self, request_type='internal', rice=10, oil=3):
        return self.env['material.request'].create({
            'request_type': request_type,
            'source_location_id': self.source.id,
            'dest_location_id': self.dest.id,
            'line_ids': [(0, 0, {'product_id': self.rice.id, 'quantity': rice}),
                         (0, 0, {'product_id': self.oil.id, 'quantity': oil})],
        })

    def _line(self, request, product):
        return request.line_ids.filtered(lambda l: l.product_id == product)

    def _validate(self, picking):
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
        picking.move_ids.picked = True
        picking._action_done()

    # ── Material Request ─────────────────────────────────────────────────
    def test_shortage_shown_before_approval(self):
        request = self._request()
        rice = self._line(request, self.rice)
        self.assertEqual(rice.on_hand_qty, 4)
        self.assertEqual(rice.free_qty, 4)
        self.assertEqual(rice.live_shortage_qty, 6)
        self.assertEqual(self._line(request, self.oil).live_shortage_qty, 0)
        self.assertTrue(request.shortage_warning)

    def test_approval_transfers_what_is_there_and_records_the_shortage(self):
        request = self._request()
        requisitions_before = self.env['purchase.requisition'].search_count([])
        request._approve_request()
        self.assertEqual(request.state, 'pending')
        self.assertEqual(self.env['purchase.requisition'].search_count([]), requisitions_before,
                         'no Purchase Request is made by the approval')
        self.assertEqual(len(request.picking_ids), 1)
        moves = request.picking_ids.move_ids
        self.assertEqual(moves.filtered(lambda m: m.product_id == self.rice).product_uom_qty, 4)
        self.assertEqual(moves.filtered(lambda m: m.product_id == self.oil).product_uom_qty, 3)
        self.assertEqual(self._line(request, self.rice).shortage_qty, 6)
        self.assertEqual(self._line(request, self.oil).shortage_qty, 0)
        self.assertTrue(request.has_shortage)
        self.assertEqual(self._line(request, self.rice).remaining_qty, 6)
        self.assertFalse(request.shortage_picking_id)

    def test_nothing_available_no_transfer(self):
        request = self._request(rice=10, oil=0.0)
        request.line_ids.filtered(lambda l: l.product_id == self.oil).unlink()
        self.env['stock.quant']._update_available_quantity(self.rice, self.source, -4)
        request._approve_request()
        self.assertFalse(request.picking_ids)
        self.assertEqual(request.line_ids.shortage_qty, 10)
        self.assertEqual(request.state, 'pending')

    def test_transfer_remaining_then_done(self):
        request = self._request()
        request._approve_request()
        self._validate(request.picking_ids)
        self.assertEqual(request.state, 'pending', 'the shortage is still to be transferred')
        self.assertTrue(request.has_remaining)
        with self.assertRaises(ValidationError):
            request.action_transfer_remaining()  # nothing arrived yet
        self.env['stock.quant']._update_available_quantity(self.rice, self.source, 6)
        request.action_transfer_remaining()
        self.assertEqual(len(request.picking_ids), 2)
        remaining = request.picking_ids.filtered(lambda p: p.state != 'done')
        self.assertEqual(remaining.move_ids.product_id, self.rice)
        self.assertEqual(remaining.move_ids.product_uom_qty, 6)
        self.assertFalse(request.has_remaining)
        self._validate(remaining)
        self.assertEqual(request.state, 'done')

    def test_transfer_remaining_partly(self):
        request = self._request()
        request._approve_request()
        self.env['stock.quant']._update_available_quantity(self.rice, self.source, 2)
        request.action_transfer_remaining()
        self.assertEqual(self._line(request, self.rice).remaining_qty, 4)
        self.assertTrue(request.has_remaining)

    def test_purchase_type_request(self):
        request = self._request(request_type='purchase_request')
        request._approve_request()
        self.assertEqual(request.state, 'purchase_request')
        self.assertFalse(request.picking_ids)
        self.assertEqual(self._line(request, self.rice).shortage_qty, 10)
        self.assertEqual(self._line(request, self.oil).shortage_qty, 3)

    # ── Purchase Request ─────────────────────────────────────────────────
    def _approved(self, **kwargs):
        request = self._request(**kwargs)
        request._approve_request()
        return request

    def test_purchase_request_takes_the_shortage_lines(self):
        first = self._approved()
        second = self._approved(request_type='purchase_request', rice=2, oil=5)
        requisition = self.env['purchase.requisition'].create({
            'material_request_ids': [(6, 0, first.ids)]})
        self.assertFalse(requisition.is_blanket_order, 'New makes a Purchase Request')
        self.assertEqual(requisition.line_ids.product_id, self.rice, 'only the short product')
        self.assertEqual(requisition.line_ids.product_qty, 6)
        self.assertEqual(requisition.line_ids.material_request_line_id, self._line(first, self.rice))
        self.assertEqual(requisition.material_request_id, first)

        requisition.material_request_ids = [(4, second.id)]
        self.assertEqual(len(requisition.line_ids), 3)
        self.assertEqual(requisition.material_request_count, 2)
        manual = self.env['purchase.requisition.line'].create({
            'requisition_id': requisition.id, 'product_id': self.oil.id, 'product_qty': 1})

        requisition.material_request_ids = [(3, first.id)]
        self.assertEqual(requisition.line_ids.material_request_line_id.approval_id, second)
        self.assertIn(manual, requisition.line_ids, 'a line added by hand stays')
        self.assertEqual(requisition.material_request_id, second)

    def test_onchange_adds_and_removes_lines(self):
        first, second = self._approved(), self._approved(request_type='purchase_request', rice=2, oil=5)
        requisition = self.env['purchase.requisition'].new({'material_request_ids': [(6, 0, (first | second).ids)]})
        requisition._onchange_material_request_ids()
        self.assertEqual(len(requisition.line_ids), 3)
        requisition.material_request_ids = second
        requisition._onchange_material_request_ids()
        self.assertEqual(len(requisition.line_ids), 2)
        self.assertEqual(sorted(requisition.line_ids.mapped('product_qty')), [2, 5])

    def test_form_picks_and_drops_requests(self):
        """As in the browser: two requests picked, one dropped, saved."""
        first, second = self._approved(), self._approved(request_type='purchase_request', rice=2, oil=5)
        form = Form(self.env['purchase.requisition'])
        form.material_request_ids.add(first)
        form.material_request_ids.add(second)
        self.assertEqual(len(form.line_ids), 3)
        form.material_request_ids.remove(first.id)
        self.assertEqual(len(form.line_ids), 2)
        requisition = form.save()
        self.assertEqual(requisition.material_request_ids, second)
        self.assertEqual(len(requisition.line_ids), 2, 'each product once')
        self.assertEqual(requisition.line_ids.material_request_line_id, second.line_ids)
        self.assertEqual(requisition.material_request_id, second)

    def test_only_requests_with_a_shortage(self):
        no_shortage = self._approved(rice=1, oil=1)
        self.assertFalse(no_shortage.has_shortage)
        with self.assertRaises(ValidationError):
            self.env['purchase.requisition'].create({'material_request_ids': [(6, 0, no_shortage.ids)]})
        draft = self._request()
        with self.assertRaises(ValidationError):
            self.env['purchase.requisition'].create({'material_request_ids': [(6, 0, draft.ids)]})

    def test_shortage_split_over_purchase_requests(self):
        """A Purchase Request takes what is left of the shortage: a quantity
        lowered stays on the Material Request for a later Purchase Request."""
        request = self._approved(oil=12)      # short: rice 6, oil 2
        MaterialRequest = self.env['material.request']
        Requisition = self.env['purchase.requisition']
        rice, oil = self._line(request, self.rice), self._line(request, self.oil)
        self.assertIn(request, MaterialRequest.search([('is_requisition_free', '=', True)]))
        first = Requisition.create({'material_request_ids': [(6, 0, request.ids)]})
        self.assertEqual(rice.requisitioned_qty, 6)
        self.assertEqual(rice.to_requisition_qty, 0)
        self.assertNotIn(request, MaterialRequest.search([('is_requisition_free', '=', True)]))
        self.assertIn(request, MaterialRequest.search([('is_requisition_free', '=', False)]))
        with self.assertRaises(ValidationError, msg='nothing left to purchase'):
            Requisition.create({'material_request_ids': [(6, 0, request.ids)]})

        first.line_ids.filtered(lambda l: l.product_id == self.rice).product_qty = 4
        self.assertEqual(rice.to_requisition_qty, 2)
        self.assertTrue(request.is_requisition_free)
        self.assertIn(request, MaterialRequest.search([('is_requisition_free', '=', True)]))
        second = Requisition.create({'material_request_ids': [(6, 0, request.ids)]})
        self.assertEqual(second.line_ids.material_request_line_id, rice, 'only what is left')
        self.assertEqual(second.line_ids.product_qty, 2)
        self.assertEqual(request.purchase_requisition_ids, first | second)
        self.assertFalse(request.is_requisition_free)
        self.assertEqual(oil.requisitioned_qty, 2)

        first.action_cancel()
        self.assertEqual(rice.to_requisition_qty, 4, 'a cancelled Purchase Request gives its quantity back')
        self.assertEqual(oil.to_requisition_qty, 2)

    def test_line_removed_goes_back_to_the_material_request(self):
        request = self._approved(oil=12)
        requisition = self.env['purchase.requisition'].create({'material_request_ids': [(6, 0, request.ids)]})
        self.assertEqual(len(requisition.line_ids), 2)
        requisition.line_ids.filtered(lambda l: l.product_id == self.oil).unlink()
        oil = self._line(request, self.oil)
        self.assertEqual(oil.to_requisition_qty, 2)
        self.assertTrue(request.is_requisition_free)
        # saving the request again does not put the line back
        other = self._approved(request_type='purchase_request', rice=2, oil=1)
        requisition.material_request_ids = [(4, other.id)]
        self.assertNotIn(oil, requisition.line_ids.material_request_line_id)
        # the next Purchase Request takes it
        later = self.env['purchase.requisition'].create({'material_request_ids': [(6, 0, request.ids)]})
        self.assertEqual(later.line_ids.material_request_line_id, oil)
        self.assertEqual(later.line_ids.product_qty, 2)

    def test_onchange_does_not_add_back_a_removed_line(self):
        first, second = self._approved(oil=12), self._approved(request_type='purchase_request', rice=2, oil=5)
        requisition = self.env['purchase.requisition'].new({'material_request_ids': [(6, 0, first.ids)]})
        requisition._onchange_material_request_ids()
        self.assertEqual(len(requisition.line_ids), 2)
        requisition.line_ids = requisition.line_ids.filtered(lambda l: l.product_id == self.rice)
        requisition.material_request_ids = first | second
        requisition._onchange_material_request_ids()
        self.assertEqual(requisition.line_ids.material_request_line_id.approval_id, first | second)
        self.assertNotIn(self._line(first, self.oil), requisition.line_ids.material_request_line_id)

    def test_form_save_has_each_product_once(self):
        """Saved and confirmed from the form, each Material Request product is
        on the Purchase Request once (it was twice)."""
        request = self._approved(oil=12)
        form = Form(self.env['purchase.requisition'])
        form.material_request_ids.add(request)
        requisition = form.save()
        self.assertEqual(len(requisition.line_ids), 2)
        self.assertEqual(requisition.line_ids.product_id, self.rice | self.oil)
        self.assertEqual(requisition.line_ids.material_request_line_id, request.line_ids)
        requisition.action_confirm()
        self.assertEqual(len(requisition.line_ids), 2)

    def test_client_without_the_line_link_gets_no_duplicate(self):
        """A client that does not send the line's link (the field was not
        saved before) gets its plain line linked, not a second line."""
        request = self._approved(oil=12)
        requisition = self.env['purchase.requisition'].create({
            'material_request_ids': [(6, 0, request.ids)],
            'line_ids': [(0, 0, {'product_id': self.rice.id, 'product_qty': 5}),
                         (0, 0, {'product_id': self.oil.id, 'product_qty': 2})],
        })
        self.assertEqual(len(requisition.line_ids), 2)
        self.assertEqual(requisition.line_ids.material_request_line_id, request.line_ids)
        self.assertEqual(self._line(request, self.rice).to_requisition_qty, 1)

    def test_requests_chosen_while_draft(self):
        request, other = self._approved(), self._approved(request_type='purchase_request')
        requisition = self.env['purchase.requisition'].create({'material_request_ids': [(6, 0, request.ids)]})
        requisition.state = 'confirm'
        with self.assertRaises(ValidationError):
            requisition.material_request_ids = [(4, other.id)]

    def test_purchase_users_read_every_request(self):
        rule = self.env.ref('bn_material_request.material_request_rule_purchase_read')
        self.assertIn(self.env.ref('purchase.group_purchase_user'), rule.groups)
        self.assertTrue(rule.perm_read)
        self.assertFalse(rule.perm_write or rule.perm_create or rule.perm_unlink)
        purchaser = self.env['res.users'].create({
            'name': 'MR Purchaser', 'login': 'mr_purchaser', 'all_nodes': True,
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('purchase.group_purchase_user').id,
                                  self.env.ref('bn_material_request.menu_group_user').id])]})
        request = self._approved()
        self.assertNotEqual(request.user_id, purchaser)
        self.assertEqual(request.with_user(purchaser).read(['name'])[0]['name'], request.name)


@tagged('post_install', '-at_install')
class TestMaterialRequestUnits(TransactionCase):
    """A line is asked in any unit of its product's category (Dozen of a
    product kept in Units): stock, shortage, transfer, price and the Purchase
    Request follow that unit."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.source = cls.warehouse.lot_stock_id
        cls.dest = cls.env['stock.location'].create({
            'name': 'MR Unit Store', 'usage': 'internal', 'location_id': cls.warehouse.view_location_id.id})
        cls.units = cls.env.ref('uom.product_uom_unit')
        cls.dozen = cls.env.ref('uom.product_uom_dozen')
        cls.syrup = cls.env['product.product'].create({
            'name': 'MR Unit Syrup', 'detailed_type': 'product', 'uom_id': cls.units.id, 'uom_po_id': cls.units.id,
            'lst_price': 10})
        cls.env['stock.quant']._update_available_quantity(cls.syrup, cls.source, 18)

    def _request(self, quantity, uom):
        return self.env['material.request'].create({
            'request_type': 'internal', 'source_location_id': self.source.id, 'dest_location_id': self.dest.id,
            'line_ids': [(0, 0, {'product_id': self.syrup.id, 'quantity': quantity, 'product_uom_id': uom.id})],
        })

    def test_default_unit_is_the_products(self):
        request = self.env['material.request'].create({
            'request_type': 'internal', 'source_location_id': self.source.id, 'dest_location_id': self.dest.id,
            'line_ids': [(0, 0, {'product_id': self.syrup.id, 'quantity': 5})]})
        self.assertEqual(request.line_ids.product_uom_id, self.units)
        self.assertEqual(request.line_ids.unit_price, 10)

    def test_line_in_dozens(self):
        request = self._request(2, self.dozen)          # 24 units asked, 18 there
        line = request.line_ids
        self.assertEqual(line.unit_price, 120, 'a dozen costs 12 units')
        self.assertEqual(line.subtotal, 240)
        self.assertEqual(line.on_hand_qty, 1.5, 'shown in dozens')
        self.assertEqual(line.live_shortage_qty, 0.5)
        request._approve_request()
        move = request.picking_ids.move_ids
        self.assertEqual((move.product_uom, move.product_uom_qty), (self.dozen, 1.5))
        self.assertEqual(move.product_qty, 18, 'stock moves 18 units')
        self.assertEqual(line.shortage_qty, 0.5)
        self.assertEqual(line.transferred_qty, 1.5)
        self.assertEqual(line.remaining_qty, 0.5)
        # the Purchase Request buys the shortage in the same unit
        vals = self.env['purchase.requisition']._material_request_line_vals(line)
        self.assertEqual((vals[0]['product_uom_id'], vals[0]['product_qty']), (self.dozen.id, 0.5))

    def test_unit_of_another_category_refused(self):
        with self.assertRaises(ValidationError):
            self._request(1, self.env.ref('uom.product_uom_kgm'))

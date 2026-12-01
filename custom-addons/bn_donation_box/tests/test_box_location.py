from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBoxLocation(TransactionCase):
    """The boxes of a request leave from the warehouse's location marked
    Is Donation Box Location, else from the operation type's source."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.warehouse = env['stock.warehouse'].create({'name': 'Box WH', 'code': 'BOXW'})
        cls.other = env['stock.warehouse'].create({'name': 'Box WH 2', 'code': 'BOXO'})
        cls.store = env['stock.location'].create({'name': 'Box Store', 'usage': 'internal'})
        cls.picking_type = env['stock.picking.type'].create({
            'name': 'Box Issue', 'code': 'internal', 'sequence_code': 'BOXT', 'warehouse_id': cls.warehouse.id,
            'program_type': 'donation_box', 'default_location_src_id': cls.store.id,
            'default_location_dest_id': cls.warehouse.lot_stock_id.id})

    def _request(self, warehouse):
        return self.env['donation.box.request'].create({
            'warehouse_id': warehouse.id, 'picking_type_id': self.picking_type.id})

    def _flag(self, warehouse, name):
        return self.env['stock.location'].create({
            'name': name, 'usage': 'internal', 'location_id': warehouse.view_location_id.id,
            'is_donation_box_location': True})

    def test_operation_type_source_without_flag(self):
        request = self._request(self.warehouse)
        self.assertEqual(request.source_location_id, self.store)
        self.assertEqual(request.destination_location_id, self.warehouse.lot_stock_id)

    def test_marked_location_of_the_warehouse(self):
        boxes = self._flag(self.warehouse, 'Boxes')
        self._flag(self.other, 'Other Boxes')
        request = self._request(self.warehouse)
        self.assertEqual(request.source_location_id, boxes)
        self.assertEqual(request.destination_location_id, self.warehouse.lot_stock_id)

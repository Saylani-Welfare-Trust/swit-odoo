from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_dn_number import TestDnNumber


@tagged('post_install', '-at_install')
class TestLivestockPosRefund(TestDnNumber):
    """An animal bought at the POS comes into livestock; the order refunded
    from the backend removes it while it is not received yet."""

    def _livestock_order(self, n):
        order = self._save(self._ui(n, self.goat))
        records = self.env['livestock.slaugther'].search([('pos_order_id', '=', order.id)])
        self.assertTrue(records)
        return order, records

    def _refund(self, order):
        refund = self.env['pos.order'].browse(order.refund()['res_id'])
        self._pay_in_backend(refund)
        return refund

    def test_refund_removes_the_animal(self):
        order, records = self._livestock_order(101)
        self._refund(order)
        self.assertFalse(records.exists())

    def test_refund_refused_once_the_animal_is_received(self):
        order, records = self._livestock_order(102)
        records.write({'state': 'slaughtered'})
        with self.assertRaisesRegex(UserError, 'already in livestock'):
            order.refund()
        self.assertTrue(records.exists())
        self.assertEqual(order.state, 'paid')


# the set-up of TestDnNumber, not its tests (they run there)
for _name in dir(TestDnNumber):
    if _name.startswith('test_') and _name not in TestLivestockPosRefund.__dict__:
        setattr(TestLivestockPosRefund, _name, None)

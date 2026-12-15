from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDirectDepositPosOffline(TransactionCase):
    """A Direct Deposit recorded on the POS while offline is sent later with
    its own reference: recorded once, also when sent twice (sync retry)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.donor = env['res.partner'].create({'name': 'DD Offline Donor'})
        cls.bank = env['account.journal'].create({'name': 'DD Offline Bank', 'code': 'DDOB', 'type': 'bank',
                                                  'show_in_pos': True})
        cls.product = env['product.product'].create({'name': 'DD Offline Gift', 'detailed_type': 'service',
                                                     'list_price': 700})
        config = env['pos.config'].create({'name': 'DD Offline Counter'})
        cls.session = env['pos.session'].create({'config_id': config.id, 'user_id': env.uid})

    def _data(self, **kw):
        data = {'offline_ref': 'DD-1-261208-130000-ABCD', 'pos_session_id': self.session.id,
                'donor_id': self.donor.id, 'transaction_ref': 'TRX-OFF-1', 'bank_id': self.bank.id,
                'order_lines': [{'product_id': self.product.id, 'quantity': 1, 'price': 700}]}
        data.update(kw)
        return data

    def test_bank_list_for_the_pos(self):
        banks = self.env['direct.deposit'].get_bank_list()
        self.assertIn({'id': self.bank.id, 'name': self.bank.name}, banks)

    def test_sent_twice_recorded_once(self):
        DD = self.env['direct.deposit']
        first = DD.create_dd_record(self._data())
        self.assertEqual(first['status'], 'success', first)
        deposit = DD.browse(first['id'])
        self.assertEqual(first['name'], deposit.name)
        self.assertEqual(deposit.pos_offline_ref, 'DD-1-261208-130000-ABCD')
        self.assertEqual(deposit.pos_session_id, self.session)
        self.assertEqual(deposit.bank_id, self.bank)
        again = DD.create_dd_record(self._data())
        self.assertEqual(again['id'], first['id'])
        self.assertTrue(again['already'], 'not refused as a used Transaction Reference')
        self.assertEqual(DD.search_count([('transaction_ref', '=', 'TRX-OFF-1')]), 1)

    def test_reference_used_meanwhile_is_refused(self):
        DD = self.env['direct.deposit']
        DD.create_dd_record(self._data(offline_ref=False))
        result = DD.create_dd_record(self._data())
        self.assertEqual(result['status'], 'error', 'kept on the POS with the reason')
        self.assertIn('TRX-OFF-1', result['body'])

    def test_offline_donor(self):
        created = []
        Partner = type(self.env['res.partner'])

        def create_from_ui(partner_self, values):
            partner = partner_self.sudo().create({'name': values['name']})
            created.append(partner)
            return partner.id
        with patch.object(Partner, 'create_from_ui', create_from_ui, create=True):
            result = self.env['direct.deposit'].create_dd_record(self._data(
                donor_id=False, offline_partner={'ref': 'P-DD-1', 'vals': {'name': 'Offline DD Donor'}}))
        self.assertEqual(result['status'], 'success', result)
        self.assertEqual(self.env['direct.deposit'].browse(result['id']).donor_id, created[0])

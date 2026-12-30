from odoo.exceptions import ValidationError
from odoo.tests import tagged

from . import test_auto_transfer


@tagged('post_install', '-at_install')
class TestDirectDepositSecurityDeposit(test_auto_transfer.TestMedicalEquipmentAutoTransfer):
    """A security deposit paid by Direct Deposit is booked when Treasury
    clears it, on the Security Deposit Account (a liability: it is given
    back later), never on income."""

    locals().update({name: None for name in dir(test_auto_transfer.TestMedicalEquipmentAutoTransfer)
                     if name.startswith('test_')})

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        Account = env['account.account']
        Account.create({'code': 'MEDD01', 'name': 'MEDD in bank', 'account_type': 'asset_current'})
        cls.liability = Account.create({'code': 'MEDD02', 'name': 'MEDD Security deposits', 'account_type': 'liability_current'})
        cls.setup = env['direct.deposit.account.setup'].search([], limit=1) \
            or env['direct.deposit.account.setup'].create({'name': 'MEDD01'})
        cls.setup.name = 'MEDD01'
        income = Account.create({'code': 'MEDD03', 'name': 'MEDD income', 'account_type': 'income'})
        cls.sd_product = env['product.product'].create({
            'name': 'MEDD Security Deposit', 'detailed_type': 'service', 'property_account_income_id': income.id})
        cls.bank = env['account.journal'].create({'name': 'MEDD Bank', 'code': 'MEDB', 'type': 'bank'})

    def _deposit(self, request):
        return self.env['direct.deposit'].create({
            'donor_id': self.donee.id, 'bank_id': self.bank.id, 'transaction_ref': 'MEDD-%s' % request.id,
            'source_model': 'medical_equipment', 'source_record_id': request.id,
            'direct_deposit_line_ids': [(0, 0, {'product_id': self.sd_product.id, 'quantity': 1, 'amount': 1000})]})

    def test_booked_on_the_security_deposit_account(self):
        self.setup.security_deposit_account_id = self.liability
        request = self._request()
        deposit = self._deposit(request)
        deposit.action_clear()
        self.assertEqual(request.state, 'sd_received')
        self.assertEqual(deposit.move_id.state, 'posted')
        self.assertEqual({l.account_id.code: l.balance for l in deposit.move_id.line_ids},
                         {'MEDD01': 1000, 'MEDD02': -1000})

    def test_account_must_be_set(self):
        self.setup.security_deposit_account_id = False
        request = self._request()
        deposit = self._deposit(request)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            deposit.action_clear()
        self.assertEqual(deposit.state, 'draft')

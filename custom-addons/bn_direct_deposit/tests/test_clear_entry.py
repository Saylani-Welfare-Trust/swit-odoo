from odoo.tests import tagged

from odoo.addons.bn_microfinance.tests import test_microfinance


@tagged('post_install', '-at_install')
class TestDirectDepositClearEntry(test_microfinance.TestMicrofinance):
    """Clearing a direct deposit books the money received and posts it
    (Treasury confirmed it is in the bank), also when the deposit pays the
    installments of a microfinance loan."""

    # only the tests below: the microfinance ones run in their own module
    locals().update({name: None for name in dir(test_microfinance.TestMicrofinance) if name.startswith('test_')})

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        Account = env['account.account']
        cls.dd_account = Account.create({'code': 'DDCE01', 'name': 'DD in bank', 'account_type': 'asset_current'})
        setup = env['direct.deposit.account.setup'].search([], limit=1)
        if setup:
            setup.name = 'DDCE01'
        else:
            env['direct.deposit.account.setup'].create({'name': 'DDCE01'})
        cls.income = Account.create({'code': 'DDCE02', 'name': 'DD installments', 'account_type': 'income'})
        cls.installment_product = env['product.product'].create({
            'name': 'DDCE Installment', 'detailed_type': 'service', 'property_account_income_id': cls.income.id})
        cls.donation = env['product.product'].create({
            'name': 'DDCE Donation', 'detailed_type': 'service', 'property_account_income_id': cls.income.id})
        cls.bank = env['account.journal'].create({'name': 'DDCE Bank', 'code': 'DDCB', 'type': 'bank'})

    def _deposit(self, product, amount, **vals):
        return self.env['direct.deposit'].create(dict({
            'donor_id': self.donee.id, 'bank_id': self.bank.id, 'transaction_ref': 'DDCE-%s' % amount,
            'direct_deposit_line_ids': [(0, 0, {'product_id': product.id, 'quantity': 1, 'amount': amount})],
        }, **vals))

    def _entry(self, deposit):
        return {line.account_id: line.balance for line in deposit.move_id.line_ids}

    def test_deposit_entry_posted_on_clear(self):
        deposit = self._deposit(self.donation, 1500)
        deposit.action_clear()
        self.assertEqual(deposit.move_id.state, 'posted')
        self.assertEqual(self._entry(deposit), {self.dd_account: 1500, self.income: -1500})

    def test_microfinance_installments_booked(self):
        loan = self._loan(self.cash_line, self.cash_product_line)
        loan.action_move_to_treasury()
        loan.sudo()._complete_application()
        first = loan.microfinance_line_ids.sorted(lambda l: (l.due_date, l.id))[0]
        deposit = self._deposit(self.installment_product, first.amount, microfinance_id=loan.id)
        deposit.action_clear()
        self.assertEqual(first.state, 'paid')
        self.assertEqual(deposit.move_id.state, 'posted', 'the money received is booked')
        self.assertEqual(self._entry(deposit), {self.dd_account: first.amount, self.income: -first.amount})
        self.assertFalse(deposit.picking_id, 'nothing is delivered for an installment')

from odoo.addons.bn_pos_order.tests.common_pos_session import PosSessionCase


class DepositTransferCase(PosSessionCase):
    """A counter whose slips of the Zakat category wait on "Zakat in
    transit" until Journal Transfer moves them to the bank (Meezan)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        Account = env['account.account']

        def account(code, name, kind='asset_receivable'):
            return Account.create({'code': code, 'name': name, 'account_type': kind, 'reconcile': kind == 'asset_receivable'})
        cls.zakat_transit = account('JTT101', 'JTT Zakat in transit')
        company = cls.session.company_id
        company.write({
            'account_default_pos_restricted_receivable_account_id': cls.zakat_transit.id,
            'account_default_pos_unrestricted_receivable_account_id': account('JTT102', 'JTT Donation in transit').id,
            'account_default_pos_neutrnal_receivable_account_id': account('JTT103', 'JTT Other in transit').id,
            'restricted_category': 'Zakat', 'unrestricted_category': 'Donation',
            'pos_cheque_clearing_account_id': False,
        })
        cls.pos_account = account('JTT301', 'JTT POS journal account', 'asset_current')
        cls.config.journal_id = env['account.journal'].create({
            'name': 'JTT POS', 'code': 'JTTP', 'type': 'general', 'default_account_id': cls.pos_account.id})
        cls.config.cash_control = True
        cls.meezan_account = account('JTT201', 'JTT Meezan', 'asset_cash')
        cls.meezan = env['account.journal'].create({
            'name': 'JTT Meezan', 'code': 'JTTM', 'type': 'bank', 'default_account_id': cls.meezan_account.id})
        income = account('JTT401', 'JTT Zakat income', 'income')
        cls.zakat = env['product.product'].create({
            'name': 'JTT Zakat', 'detailed_type': 'service', 'taxes_id': [(5,)], 'available_in_pos': True,
            'property_account_income_id': income.id,
            'categ_id': env['product.category'].create({'name': 'Zakat'}).id})
        cls.partner.mobile = '3001112233'

    def _balance(self, account):
        self.env.flush_all()
        lines = self.env['account.move.line'].search([('account_id', '=', account.id), ('parent_state', '=', 'posted')])
        return sum(lines.mapped('balance'))

    def _close(self):
        """Close as the closing screen does: a line per cheque and the
        cashier's slips for the rest, every one deposited to Meezan."""
        session = self.session
        self.env.flush_all()
        lines = {}
        for line in session.get_auto_slip_lines():
            line['bank'] = str(self.meezan.id)
            lines.setdefault(str(line['payment_method_id']), {}).setdefault(line['type'], []).append(line)
        data = session.get_closing_control_data()
        for method in [data['default_cash_details']] + data['other_payment_methods']:
            for kind, amount in (method.get('breakdown') or {}).items():
                done = sum(l['amount'] for l in lines.get(str(method['id']), {}).get(kind, []))
                if round(amount - done, 2):
                    lines.setdefault(str(method['id']), {}).setdefault(kind, []).append(
                        {'amount': amount - done, 'ref': 'SLIP-%s' % method['id'], 'bank': str(self.meezan.id)})
        result = session.close_session_from_ui(lines=lines, cash_counted=0)
        self.assertEqual(result, {'successful': True})
        if session.move_id.state == 'draft':   # Accounts post the closing entry
            session.move_id.action_post()

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestExcludedProducts(TransactionCase):
    """Deposits and installments are left out of the Shariah totals; a product
    setting left empty (or its program not installed) excludes nothing."""

    def test_names(self):
        company = self.env.company
        Shariah = self.env['shariah.law']
        values = {'medical_equipment_security_depsoit_product': ' Security Deposit ',
                  'microfinance_intallement_product': False}
        company.write({k: v for k, v in values.items() if k in company._fields})
        expected = {'security deposit'} if 'medical_equipment_security_depsoit_product' in company._fields else set()
        self.assertEqual(Shariah._excluded_product_names(), expected)
        company.write({k: False for k in values if k in company._fields})
        self.assertEqual(Shariah._excluded_product_names(), set(), "empty settings: no error, nothing excluded")

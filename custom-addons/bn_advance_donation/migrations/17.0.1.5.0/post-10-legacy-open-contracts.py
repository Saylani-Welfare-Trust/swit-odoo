"""Open contracts made before the POS settlement keep their computed line
(used by Welfare, Microfinance and Livestock): flag them as legacy."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    contracts = env['advance.donation'].with_context(active_test=False).search(
        [('contract_type', '=', 'open_contract'), ('is_legacy_open_contract', '=', False)])
    contracts.write({'is_legacy_open_contract': True})

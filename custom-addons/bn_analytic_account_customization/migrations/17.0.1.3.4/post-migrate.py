from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """City / Zone of the Location tree also without a Location Option (a node
    two levels under the top one is a City): recomputed for every account."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    Account = env['account.analytic.account'].with_context(active_test=False)
    accounts = Account.search([], order='parent_path')
    for field in ('city_id', 'zone_id'):
        env.add_to_compute(Account._fields[field], accounts)
    accounts.flush_recordset(['city_id', 'zone_id'])

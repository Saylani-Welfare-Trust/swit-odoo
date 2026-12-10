"""Sadqa e Jariya is paid through the bank, not at the POS: its POS Action
group and the access rights it gave are removed (the group was noupdate, so
the upgrade alone keeps it)."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for xmlid in ('access_sadqa_jariya_pos', 'access_sadqa_jariya_line_pos',
                  'access_sadqa_jariya_recurring_line_pos', 'group_sadqa_jariya_pos_action'):
        record = env.ref('bn_sadqa_e_jariya.%s' % xmlid, raise_if_not_found=False)
        if record:
            record.unlink()

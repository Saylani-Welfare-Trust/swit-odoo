from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Welfare Profile shows Record Search, which needs Profile Management /
    User: give it to the role (its group file is not updated on upgrade)."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    profile = env.ref('bn_welfare.group_welfare_profile', raise_if_not_found=False)
    user = env.ref('bn_profile_management.profile_management_user_group', raise_if_not_found=False)
    if profile and user:
        profile.implied_ids = [(4, user.id)]

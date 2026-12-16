from . import models


def post_init_hook(env):
    env['ir.model.access']._bn_grant_analytic_administrators()

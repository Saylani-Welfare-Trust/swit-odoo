# -*- coding: utf-8 -*-
from odoo import api, fields, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    # The Cities a user works in for the Donation Box records (record rules and
    # City pickers): the City of each analytic account in the user's scope
    # (res.users.scope_analytic_account_ids of bn_stock_location: the accounts of
    # their Allowed Locations with sub-locations, Allowed Warehouses and the
    # locations of their Branch / Zone / City, plus their employee's Branch).
    # Matched at City level, unlike the Branch-level rules of the other modules.
    city_access_ids = fields.Many2many(
        'account.analytic.account', string="Donation Box Cities", compute='_compute_city_access_ids',
        compute_sudo=True,
        help="City of each of the user's Branches / Sites.")

    @api.depends('all_nodes', 'allowed_node_ids', 'employee_ids.analytic_account_id')
    @api.depends_context('company')
    def _compute_city_access_ids(self):
        Account = self.env['account.analytic.account'].sudo()
        all_cities = None
        for user in self:
            if user.all_nodes:
                if all_cities is None:
                    all_cities = Account.search([('city_id', '!=', False)]).city_id
                user.city_access_ids = all_cities
                continue
            # the City of each Branch / Site in scope (a Province gives its
            # Cities), and of the employee's own branch
            nodes = user.node_scope_ids | user.employee_ids.analytic_account_id
            user.city_access_ids = nodes.city_id

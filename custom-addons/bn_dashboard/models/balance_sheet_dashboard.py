# -*- coding: utf-8 -*-
from odoo import api, models


class BnBalanceSheetDashboard(models.TransientModel):
    _name = 'bn.balance.sheet.dashboard'
    _description = 'Balance Sheet Dashboard'

    @api.model
    def create_wizard(self):
        """Create a fresh wizard record for the balance sheet report."""
        wizard = self.env['dynamic.balance.sheet.report'].create({})
        return {'wizard_id': wizard.id}

    @api.model
    def get_report_data(self, wizard_id=None, comparison=False,
                        comparison_type=None):
        """Return the full balance sheet payload for the given wizard."""
        if wizard_id:
            wizard = self.env['dynamic.balance.sheet.report'].browse(wizard_id)
            if not wizard.exists():
                wizard = self.env['dynamic.balance.sheet.report'].create({})
        else:
            wizard = self.env['dynamic.balance.sheet.report'].create({})

        data, filters, datas = wizard.view_report(
            wizard.id, comparison, comparison_type
        )
        return {
            'data': data,
            'filters': filters,
            'datas': datas,
            'wizard_id': wizard.id,
        }

    @api.model
    def apply_filter(self, wizard_id, vals):
        """Apply a filter to the balance sheet wizard.

        ``vals`` can be either a date shortcut string ('month', 'quarter',
        'year', 'last-month', 'last-quarter', 'last-year') or a dict
        containing date_from / date_to / journal_ids / account_ids /
        analytic_ids / target.
        """
        wizard = self.env['dynamic.balance.sheet.report'].browse(wizard_id)
        if not wizard.exists():
            return []
        return wizard.filter(vals)

    @api.model
    def get_comparison_months(self, wizard_id, count):
        return self.env['dynamic.balance.sheet.report'].comparison_filter(
            wizard_id, count
        )

    @api.model
    def get_comparison_years(self, wizard_id, count):
        return self.env['dynamic.balance.sheet.report'].comparison_filter_year(
            wizard_id, count
        )
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Employee pickers now offer the employees of the document's City.
    Refresh the employees' stored Zone / City from their Branch (some were left
    empty when the Location tree was filled after the employees), and list the
    employees without a Branch: they are offered on no document."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    Employee = env['hr.employee'].with_context(active_test=False)
    employees = Employee.search([])
    env.add_to_compute(Employee._fields['zone_id'], employees)
    env.add_to_compute(Employee._fields['city_id'], employees)
    employees.flush_recordset(['zone_id', 'city_id'])
    missing = Employee.search([('analytic_account_id', '=', False), ('active', '=', True)])
    if missing:
        _logger.warning("%d active employee(s) have no Branch and are offered on no document "
                        "(Installer, Rider, Officer pickers): %s", len(missing),
                        ', '.join(missing.mapped('name')[:50]))

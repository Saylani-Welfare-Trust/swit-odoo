from odoo import _, api, models
from odoo.exceptions import ValidationError
from odoo.osv import expression


class AccountAnalyticAccountEmployees(models.Model):
    _inherit = 'account.analytic.account'

    def _node_employee_domain(self):
        """Employees who work for this Branch / Site: those of its City, or, for
        an account above the City level, those of the accounts under it."""
        self.ensure_one()
        node = self.sudo()
        # read through the employee's Branch: hr.employee.city_id is a stored copy
        if node.city_id:
            return [('analytic_account_id.city_id', '=', node.city_id.id)]
        return [('analytic_account_id', 'child_of', node.id)]


class HrEmployeeNodeScope(models.Model):
    _inherit = 'hr.employee'

    @api.model
    def _search(self, domain, *args, **kwargs):
        """Employee pickers of a document (Installer, Rider, Officer, ...): with
        ``employee_node`` (the document's Branch / Site) in the context, offer
        only the employees of its City. The documents check it again on save
        (node.document.mixin._check_node_employees)."""
        node_id = self.env.context.get('employee_node')
        if node_id and isinstance(node_id, int):
            node = self.env['account.analytic.account'].browse(node_id).exists()
            if node:
                domain = expression.AND([domain or [], node._node_employee_domain()])
        return super()._search(domain, *args, **kwargs)


class NodeDocumentEmployees(models.AbstractModel):
    _inherit = 'node.document.mixin'

    @api.model
    def _node_employee_fields(self):
        """Employee fields assigned on the document (Installer, Rider, Officer):
        they must be employees of the document's City. Their pickers pass
        ``employee_node`` in their context."""
        return []

    def _check_node_employees(self, fields=None):
        # a system flow recording under a placeholder employee (the "Foreign
        # Currency" rider) passes skip_node_employee_check
        if self.env.context.get('skip_node_employee_check'):
            return
        names = fields or self._node_employee_fields()
        Employee = self.env['hr.employee'].sudo()
        for record in self.sudo():
            node = record.node_id
            if not node:
                continue
            for name in names:
                employees = record[name]
                if not employees:
                    continue
                allowed = Employee.search(expression.AND([[('id', 'in', employees.ids)],
                                                          node._node_employee_domain()]))
                wrong = employees - allowed
                if wrong:
                    raise ValidationError(_(
                        "%(employee)s cannot be the %(field)s of %(document)s: they do not work in "
                        "%(city)s (their Branch: %(branch)s).",
                        employee=', '.join(wrong.mapped('name')),
                        field=record._fields[name].string, document=record.display_name,
                        city=(node.city_id or node).display_name,
                        branch=', '.join(b.display_name for b in wrong.mapped('analytic_account_id')) or _('none')))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if self._node_employee_fields():
            records._check_node_employees()
        return records

    def write(self, vals):
        res = super().write(vals)
        names = [f for f in self._node_employee_fields() if f in vals]
        if names:
            self._check_node_employees(names)
        return res

import logging

from odoo import api, models

_logger = logging.getLogger(__name__)

# Analytic set-up: accounts (the Branch / Site tree among them), plans and
# their applicability, distribution models.
ANALYTIC_MODELS = ('account.analytic.account', 'account.analytic.plan',
                   'account.analytic.applicability', 'account.analytic.distribution.model')
MODULE = 'bn_analytic_account_customization'
# who may change them: Administrator all, Manager create and edit
OWN_GROUPS = ('analytic_account_customization_user_group', 'analytic_account_customization_manager_group',
              'analytic_account_customization_audit_group', 'analytic_account_customization_admin_group')


class IrModelAccess(models.Model):
    _inherit = 'ir.model.access'

    @api.model
    def _bn_lock_standard_analytic_access(self):
        """The access rights Odoo gives on the analytic set-up (Analytic
        Accounting, Accountant, Billing, Sales ...) become read-only: only the
        Analytical Account Enhancement groups change it. Run at each upgrade of
        this module (after the modules that define those rights)."""
        own = self.env['res.groups']
        for xmlid in OWN_GROUPS:
            own |= self.env.ref('%s.%s' % (MODULE, xmlid))
        wide = self.sudo().with_context(active_test=False).search([
            ('model_id.model', 'in', ANALYTIC_MODELS), ('group_id', 'not in', own.ids),
            '|', '|', ('perm_write', '=', True), ('perm_create', '=', True), ('perm_unlink', '=', True)])
        if wide:
            _logger.info("Analytic set-up read-only for: %s",
                         ', '.join('%s (%s)' % (a.name, a.group_id.name or 'everyone') for a in wide))
            wide.write({'perm_write': False, 'perm_create': False, 'perm_unlink': False})
        return True

    @api.model
    def _bn_grant_analytic_administrators(self):
        """Settings administrators keep changing the analytic set-up: they get
        the Analytical Account Enhancement Administrator group (installation
        and the upgrade that made the set-up read-only, not every upgrade)."""
        admin_group = self.env.ref('%s.analytic_account_customization_admin_group' % MODULE)
        users = self.env.ref('base.group_system').users.filtered(lambda u: not u.share) - admin_group.users
        if users:
            admin_group.sudo().write({'users': [(4, user.id) for user in users]})
        return users

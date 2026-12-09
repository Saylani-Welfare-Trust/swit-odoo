# -*- coding: utf-8 -*-
"""Menus, record rules, access rights and groups changed by an administrator
are kept as set: a module upgrade (even "update all") no longer puts back the
module's version.

How: the record's external IDs get ``noupdate``, which Odoo's loader honours
for XML, menuitems and access-right CSV files. ``bn_kept`` marks the IDs set
this way (and ``bn_kept_noupdate_was`` their flag before), so "Follow Module
Updates" can undo it, and so the bn upgrade steps that write groups directly
skip them too.

Only changes made while the system runs count (the registry is ready);
module installs and upgrades load data before that and are never marked.
"""
import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

# The fields an administrator sets; anything else (e.g. a group's users,
# computed names) does not mark the record.
KEPT_FIELDS = {
    'ir.ui.menu': {'name', 'parent_id', 'sequence', 'active', 'groups_id', 'action', 'web_icon'},
    'ir.rule': {'name', 'model_id', 'domain_force', 'groups', 'active',
                'perm_read', 'perm_write', 'perm_create', 'perm_unlink'},
    'ir.model.access': {'name', 'model_id', 'group_id', 'active',
                        'perm_read', 'perm_write', 'perm_create', 'perm_unlink'},
    'res.groups': {'name', 'category_id', 'implied_ids', 'comment', 'share'},
}


def _admin_change(env):
    """A change made while the system runs, not by a module install / upgrade."""
    return env.registry.ready and not env.context.get('bn_not_kept')


class IrModelData(models.Model):
    _inherit = 'ir.model.data'

    bn_kept = fields.Boolean(
        'Kept as Set by Administrator', readonly=True,
        help='Changed by an administrator: module upgrades leave this record as it is.')
    bn_kept_noupdate_was = fields.Boolean(readonly=True)

    @api.model
    def _bn_keep(self, records):
        """Keep these records as they are now: upgrades no longer update them."""
        if not records:
            return
        rows = self.sudo().search([('model', '=', records._name), ('res_id', 'in', records.ids),
                                   ('bn_kept', '=', False)])
        for row in rows:
            row.write({'bn_kept': True, 'bn_kept_noupdate_was': row.noupdate, 'noupdate': True})
        if rows:
            _logger.info('Kept as set by %s: %s', self.env.user.login,
                         ', '.join(rows.mapped('complete_name')))

    @api.model
    def _bn_kept_ids(self, records):
        return set(self.sudo().search([('model', '=', records._name), ('res_id', 'in', records.ids),
                                       ('bn_kept', '=', True)]).mapped('res_id'))

    @api.model
    def _bn_follow_module(self, records):
        """Undo: the next upgrade of the module puts its version back."""
        for row in self.sudo().search([('model', '=', records._name), ('res_id', 'in', records.ids),
                                       ('bn_kept', '=', True)]):
            row.write({'noupdate': row.bn_kept_noupdate_was, 'bn_kept': False, 'bn_kept_noupdate_was': False})


class KeptByAdmin(models.AbstractModel):
    """Shared behaviour of the four models (inherited by each of them)."""
    _name = 'bn.kept.by.admin'
    _description = 'Kept as Set by Administrator'

    bn_kept = fields.Boolean('Kept as Set by Administrator', compute='_compute_bn_kept',
                             search='_search_bn_kept')

    def _compute_bn_kept(self):
        kept = self.env['ir.model.data']._bn_kept_ids(self)
        for record in self:
            record.bn_kept = record.id in kept

    def _search_bn_kept(self, operator, value):
        ids = self.env['ir.model.data'].sudo().search(
            [('model', '=', self._name), ('bn_kept', '=', True)]).mapped('res_id')
        positive = (operator == '=') == bool(value)
        return [('id', 'in' if positive else 'not in', ids)]

    def _bn_mark_kept(self, vals):
        if _admin_change(self.env) and KEPT_FIELDS[self._name] & set(vals):
            self.env['ir.model.data']._bn_keep(self)

    def _bn_unlink_split(self):
        """Records a module created would come back with its next upgrade:
        they are archived (and kept archived) instead of deleted. Returns
        the records to really delete."""
        if not _admin_change(self.env) or 'active' not in self._fields or self.env.context.get('bn_force_unlink'):
            return self
        from_module = self.filtered(lambda r: r.get_external_id().get(r.id))
        if from_module:
            from_module.write({'active': False})
            _logger.info('%s %s come from a module: archived instead of deleted', self._name, from_module.ids)
        return self - from_module

    def action_bn_follow_module(self):
        self.env['ir.model.data']._bn_follow_module(self)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success', 'message': _(
                'The next upgrade of their modules will set these records again.')},
        }


# write / unlink are defined on each model (not the mixin) so they run before
# the standard ones (e.g. a menu's unlink detaches its submenus first).

class IrUiMenu(models.Model):
    _name = 'ir.ui.menu'
    _inherit = ['ir.ui.menu', 'bn.kept.by.admin']

    def write(self, vals):
        res = super().write(vals)
        self._bn_mark_kept(vals)
        return res

    def unlink(self):
        return super(IrUiMenu, self._bn_unlink_split()).unlink()


class IrRule(models.Model):
    _name = 'ir.rule'
    _inherit = ['ir.rule', 'bn.kept.by.admin']

    def write(self, vals):
        res = super().write(vals)
        self._bn_mark_kept(vals)
        return res

    def unlink(self):
        return super(IrRule, self._bn_unlink_split()).unlink()


class IrModelAccess(models.Model):
    _name = 'ir.model.access'
    _inherit = ['ir.model.access', 'bn.kept.by.admin']

    def write(self, vals):
        res = super().write(vals)
        self._bn_mark_kept(vals)
        return res

    def unlink(self):
        return super(IrModelAccess, self._bn_unlink_split()).unlink()


class ResGroups(models.Model):
    _name = 'res.groups'
    _inherit = ['res.groups', 'bn.kept.by.admin']

    def write(self, vals):
        # The Menus and Record Rules tabs of a group change those menus and rules
        menus = rules = None
        if _admin_change(self.env):
            if 'menu_access' in vals:
                menus = self.mapped('menu_access')
            if 'rule_groups' in vals:
                rules = self.mapped('rule_groups')
        res = super().write(vals)
        self._bn_mark_kept(vals)
        Data = self.env['ir.model.data']
        if menus is not None:
            after = self.mapped('menu_access')
            Data._bn_keep((menus - after) | (after - menus))
        if rules is not None:
            after = self.mapped('rule_groups')
            Data._bn_keep((rules - after) | (after - rules))
        return res

    @api.model
    def _bn_write_unless_kept(self, ids, vals):
        """For module data that sets groups on every upgrade: groups an
        administrator changed keep their settings."""
        groups = self.browse(ids).exists()
        kept = self.env['ir.model.data']._bn_kept_ids(groups)
        rest = groups.filtered(lambda g: g.id not in kept)
        if rest:
            rest.write(vals)


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    def execute(self):
        # Settings switches add groups to "Internal User" etc.: they follow
        # the Settings page, not an administrator's change of the group itself.
        return super(ResConfigSettings, self.with_context(bn_not_kept=True)).execute()

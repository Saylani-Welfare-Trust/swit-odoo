# -*- coding: utf-8 -*-
from contextlib import contextmanager

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAdminKept(TransactionCase):
    """What an administrator sets on menus, record rules, access rights and
    groups is kept through module upgrades."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Data = cls.env['ir.model.data']
        cls.menu = cls.env.ref('base.menu_management')               # Apps
        cls.rule = cls.env.ref('base.res_partner_bank_rule')
        cls.access = cls.env.ref('base.access_res_partner_group_partner_manager')
        cls.group = cls.env.ref('base.group_partner_manager')
        cls.system = cls.env.ref('base.group_system')
        cls.erp = cls.env.ref('base.group_erp_manager')

    def _row(self, record):
        return self.Data.search([('model', '=', record._name), ('res_id', '=', record.id)], limit=1)

    @contextmanager
    def _upgrading(self):
        """As during a module install / upgrade (data loaded before the
        registry is ready)."""
        ready = self.registry.ready
        self.registry.ready = False
        try:
            yield
        finally:
            self.registry.ready = ready

    def _upgrade(self, record, values):
        """The module loads its version of the record, as an upgrade does."""
        xmlid = record.get_external_id()[record.id]
        with self._upgrading():
            record._load_records([{'xml_id': xmlid, 'values': values, 'noupdate': False}], update=True)

    def test_menu_groups_kept_through_upgrade(self):
        self.menu.write({'groups_id': [(6, 0, [self.erp.id])]})
        row = self._row(self.menu)
        self.assertTrue(row.bn_kept and row.noupdate)
        self.assertTrue(self.menu.bn_kept)
        self._upgrade(self.menu, {'name': 'Apps', 'groups_id': [(6, 0, [self.system.id])]})
        self.assertEqual(self.menu.groups_id, self.erp, "the administrator's groups stay")

    def test_hidden_menu_stays_hidden(self):
        self.menu.write({'active': False})
        self._upgrade(self.menu, {'name': 'Apps', 'active': True})
        self.assertFalse(self.menu.active)

    def test_deleted_module_menu_is_archived(self):
        self.menu.unlink()
        self.assertTrue(self.menu.exists(), 'kept, so the upgrade cannot create it again')
        self.assertFalse(self.menu.active)
        self.assertTrue(self._row(self.menu).bn_kept)
        self._upgrade(self.menu, {'name': 'Apps', 'active': True})
        self.assertFalse(self.menu.active)

    def test_own_records_really_deleted(self):
        menu = self.env['ir.ui.menu'].create({'name': 'My Menu'})
        menu.unlink()
        self.assertFalse(menu.exists())

    def test_rule_and_access_kept(self):
        self.rule.write({'perm_unlink': False, 'groups': [(4, self.system.id)]})
        self._upgrade(self.rule, {'perm_unlink': True, 'groups': [(5,)]})
        self.assertFalse(self.rule.perm_unlink)
        self.assertIn(self.system, self.rule.groups)
        self.access.write({'perm_write': True})
        self._upgrade(self.access, {'perm_write': False})
        self.assertTrue(self.access.perm_write)

    def test_group_tabs_mark_menus_and_rules(self):
        """The Menus and Record Rules tabs of a group change menus / rules."""
        self.group.write({'menu_access': [(4, self.menu.id)], 'rule_groups': [(4, self.rule.id)]})
        self.assertTrue(self._row(self.menu).bn_kept)
        self.assertTrue(self._row(self.rule).bn_kept)
        self.group.write({'implied_ids': [(4, self.erp.id)]})
        self.assertTrue(self._row(self.group).bn_kept)

    def test_group_upgrade_step_skips_kept_group(self):
        self.group.write({'comment': 'Set by the administrator'})
        self.env['res.groups']._bn_write_unless_kept([self.group.id], {'comment': 'From the module'})
        self.assertEqual(self.group.comment, 'Set by the administrator')
        other = self.env.ref('base.group_no_one')
        self.env['res.groups']._bn_write_unless_kept([other.id], {'comment': 'From the module'})
        self.assertEqual(other.comment, 'From the module')

    def test_users_and_upgrades_do_not_mark(self):
        user = self.env['res.users'].create({'name': 'Kept U', 'login': 'kept_u'})
        self.group.write({'users': [(4, user.id)]})
        self.assertFalse(self._row(self.group).bn_kept, 'giving a group to users is not a group setting')
        with self._upgrading():
            self.menu.write({'groups_id': [(6, 0, [self.erp.id])]})
        self.assertFalse(self._row(self.menu).bn_kept, 'module data is not an administrator change')

    def test_settings_switches_do_not_mark(self):
        self.env['res.config.settings'].create({}).execute()
        self.assertFalse(self._row(self.env.ref('base.group_user')).bn_kept)

    def test_follow_module_again(self):
        was = self._row(self.menu).noupdate
        self.menu.write({'sequence': 999})
        self.menu.action_bn_follow_module()
        row = self._row(self.menu)
        self.assertFalse(row.bn_kept)
        self.assertEqual(row.noupdate, was, 'its flag before the administrator changed it')
        self._upgrade(self.menu, {'name': 'Apps', 'sequence': 1000})
        self.assertEqual(self.menu.sequence, 1000, 'the module sets it again')
        self.assertFalse(self.env['ir.ui.menu'].search([('bn_kept', '=', True), ('id', '=', self.menu.id)]))

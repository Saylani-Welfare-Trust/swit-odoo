from odoo import _, api, fields, models, tools
from odoo.exceptions import AccessError, UserError


class BnDeletedRecord(models.Model):
    """A document deleted with remarks: hidden everywhere, kept, restorable."""
    _name = 'bn.deleted.record'
    _description = 'Deleted Record'
    _order = 'deleted_on desc, id desc'
    _rec_name = 'res_name'

    res_model = fields.Char('Model', required=True, index=True, readonly=True)
    res_model_name = fields.Char('Document Type', readonly=True)
    res_id = fields.Many2oneReference('Record ID', model_field='res_model', required=True, index=True, readonly=True)
    res_name = fields.Char('Document', readonly=True)
    remarks = fields.Text('Remarks', required=True, readonly=True)
    deleted_by_id = fields.Many2one('res.users', 'Deleted By', required=True, readonly=True, ondelete='restrict')
    deleted_on = fields.Datetime('Deleted On', required=True, readonly=True)
    restored = fields.Boolean('Restored', readonly=True, index=True)
    restored_by_id = fields.Many2one('res.users', 'Restored By', readonly=True, ondelete='restrict')
    restored_on = fields.Datetime('Restored On', readonly=True)
    parent_id = fields.Many2one('bn.deleted.record', 'Deleted With', readonly=True, ondelete='cascade', index=True,
                                help='The document this line was deleted with: it is restored with it.')
    child_ids = fields.One2many('bn.deleted.record', 'parent_id', 'Lines Deleted With It', readonly=True)

    @api.model
    @tools.ormcache('res_model')
    def _deleted_ids(self, res_model):
        """Ids of the documents of ``res_model`` deleted and not restored."""
        self.flush_model(['res_model', 'res_id', 'restored'])
        self.env.cr.execute(
            "SELECT res_id FROM bn_deleted_record WHERE res_model = %s AND NOT COALESCE(restored, FALSE)",
            [res_model])
        return frozenset(row[0] for row in self.env.cr.fetchall())

    @api.model
    def get_soft_delete_models(self):
        """For the screens: the models whose Delete asks for remarks."""
        return sorted(name for name, model in self.env.registry.items() if model._bn_soft_delete_enabled())

    def _record(self):
        self.ensure_one()
        if self.res_model not in self.env:
            return None
        return self.env[self.res_model].browse(self.res_id).exists()

    def action_open_record(self):
        self.ensure_one()
        record = self._record()
        if not record:
            raise UserError(_('This document no longer exists.'))
        return {
            'type': 'ir.actions.act_window',
            'res_model': self.res_model,
            'res_id': self.res_id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }

    def _lines_deleted_with(self):
        lines = self.child_ids.filtered(lambda e: not e.restored)
        return lines | lines._lines_deleted_with() if lines else lines

    def action_restore(self):
        if not self.env.su and not self.env.user.has_group('bn_soft_delete.group_restore_deleted'):
            raise AccessError(_('Only "Restore Deleted Records" users can restore a document.'))
        for entry in self:
            if entry.restored:
                raise UserError(_('%s is already restored.', entry.res_name))
            if entry.parent_id and not entry.parent_id.restored:
                raise UserError(_('%(line)s was deleted with %(document)s: restore %(document)s.',
                                  line=entry.res_name, document=entry.parent_id.res_name))
            record = entry._record()
            if not record:
                raise UserError(_('%s no longer exists: it cannot be restored.', entry.res_name))
        # the lines deleted with them come back with them
        entries = self | self._lines_deleted_with()
        entries.write({'restored': True, 'restored_by_id': self.env.uid, 'restored_on': fields.Datetime.now()})
        self.env.registry.clear_cache()
        for entry in entries.filtered(lambda e: e._record()):
            entry._record().sudo().message_post(
                body=_('Restored (it had been deleted by %(user)s on %(date)s: %(remarks)s)',
                       user=entry.deleted_by_id.name, date=tools.format_datetime(self.env, entry.deleted_on),
                       remarks=entry.remarks),
                author_id=self.env.user.partner_id.id)
        return True

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.http import request
from odoo.osv import expression


class _DryRun(Exception):
    """Ends the trial delete: everything it did is rolled back."""


# Lines kept on their document by a link that is not "cascade": they are
# deleted (hidden) and restored with it too.
OWNED_LINES = {
    'welfare': ('welfare_line_ids',),
    'microfinance': ('microfinance_line_ids',),
}


def not_deleted_sql(model, alias):
    """SQL condition: the row ``alias`` of ``model`` is not deleted with
    remarks. For the queries that read a document table directly."""
    return ("NOT EXISTS (SELECT 1 FROM bn_deleted_record bdr WHERE bdr.res_model = '%s' "
            "AND bdr.res_id = %s.id AND NOT COALESCE(bdr.restored, FALSE))" % (model.replace("'", ""), alias))


class Base(models.AbstractModel):
    _inherit = 'base'

    @classmethod
    def _bn_soft_delete_enabled(cls):
        """The documents of the BytesNode modules: the bn models with a chatter."""
        return (not cls._abstract and not cls._transient
                and (cls._original_module or '').startswith('bn_')
                and cls._name != 'bn.deleted.record'
                and 'message_ids' in cls._fields)

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, access_rights_uid=None):
        # a document deleted with remarks is hidden everywhere; it is still
        # read by its id (fetch() reads through this search: opening it from
        # Deleted Records, its name on the documents linked to it...)
        if (self._bn_soft_delete_enabled() and not self.env.context.get('bn_show_deleted')
                and not self._bn_is_read_by_id(domain)):
            deleted = self.env['bn.deleted.record']._deleted_ids(self._name)
            if deleted:
                domain = expression.AND([domain or [], [('id', 'not in', list(deleted))]])
        return super()._search(domain, offset=offset, limit=limit, order=order, access_rights_uid=access_rights_uid)

    def _bn_is_read_by_id(self, domain):
        """The search fetch() makes to read records: by their ids, archived ones
        included (see BaseModel.fetch)."""
        return (self.env.context.get('active_test', True) is False
                and isinstance(domain, (list, tuple)) and len(domain) == 1
                and isinstance(domain[0], (list, tuple)) and tuple(domain[0][:2]) == ('id', 'in'))

    def unlink(self):
        # from the screens these documents are deleted with remarks (Delete asks
        # for them): a plain delete request is refused. What the programs delete
        # themselves goes through.
        if (self._bn_soft_delete_enabled() and not self.env.context.get('bn_soft_delete_trial')
                and request and getattr(request, 'params', None)
                and request.params.get('method') == 'unlink' and request.params.get('model') == self._name):
            raise UserError(_('Remarks are required to delete "%s": use Delete and enter them.', self._description))
        return super().unlink()

    def bn_soft_delete(self, remarks):
        """Delete with remarks: the documents are hidden and kept, the remarks,
        who and when recorded on each (chatter) and in Deleted Records."""
        if not self._bn_soft_delete_enabled():
            raise UserError(_('"%s" cannot be deleted with remarks.', self._description))
        remarks = (remarks or '').strip()
        if not remarks:
            raise UserError(_('Please enter the remarks: why is it deleted?'))
        records = self.exists()
        deleted = self.env['bn.deleted.record']._deleted_ids(self._name)
        already = records.filtered(lambda r: r.id in deleted)
        if already:
            raise UserError(_('Already deleted: %s', ', '.join(already.mapped('display_name'))))
        if not records:
            return True
        records._bn_trial_unlink()
        records._bn_record_deletion(remarks, fields.Datetime.now())
        self.env.registry.clear_cache()
        return True

    def _bn_record_deletion(self, remarks, now, parent_entries=None):
        """Deleted Records entries of ``self`` (and of their lines, deleted with
        them), and the remarks in each document's chatter."""
        Entry = self.env['bn.deleted.record'].sudo()
        deleted = Entry._deleted_ids(self._name)
        records = self.filtered(lambda r: r.id not in deleted)
        if not records:
            return Entry
        model_name = self.env['ir.model']._get(self._name).name or self._description
        entries = Entry.create([{
            'res_model': self._name,
            'res_model_name': model_name,
            'res_id': rec.id,
            'res_name': rec.sudo().display_name,
            'remarks': remarks,
            'deleted_by_id': self.env.uid,
            'deleted_on': now,
            'parent_id': parent_entries[rec.id].id if parent_entries else False,
        } for rec in records])
        for rec in records.sudo():
            rec.message_post(body=_('Deleted. Remarks: %s', remarks), author_id=self.env.user.partner_id.id)
        by_record = {entry.res_id: entry for entry in entries}
        for children, link in records._bn_owned_lines():
            children = children.with_env(self.env)
            parents = {child.id: by_record[child[link].id] for child in children.sudo()}
            children._bn_record_deletion(remarks, now, parents)
        return entries

    def _bn_owned_lines(self):
        """[(lines, their link to the document)]: the lines of these documents
        that are documents too, deleted and restored with them: those removed
        with them by a real delete (cascade) and the OWNED_LINES."""
        result = []
        for field in self._fields.values():
            if field.type != 'one2many' or field.compute or not field.inverse_name:
                continue
            Line = self.env[field.comodel_name]
            if Line._name == self._name or not Line._bn_soft_delete_enabled():
                continue
            inverse = Line._fields.get(field.inverse_name)
            if inverse is None or inverse.type != 'many2one' or not inverse.store:
                continue
            if inverse.ondelete == 'cascade' or field.name in OWNED_LINES.get(self._name, ()):
                lines = Line.sudo().search([(field.inverse_name, 'in', self.ids)])
                if lines:
                    result.append((lines, field.inverse_name))
        return result

    def _bn_trial_unlink(self):
        """Delete for real, as the user, then roll back: the user's delete
        rights and every rule of the document (status checks...) apply, as
        for a real delete, and nothing is removed."""
        self.env.flush_all()
        try:
            with self.env.cr.savepoint():
                self.with_context(bn_soft_delete_trial=True).unlink()
                self.env.flush_all()
                raise _DryRun()
        except _DryRun:
            pass
        finally:
            self.env.invalidate_all()

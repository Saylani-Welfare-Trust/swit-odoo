"""Delete in the first state.

A document of the BytesNode modules (a bn model with a chatter and a status)
is deleted only while it is in its first state (Draft for most), by the users
who may create it. Its lines (bn models without a status of their own,
belonging to such a document) are deleted only while their document is in
its first state. Checked on what users delete from the screens; what the
programs delete themselves (clean-ups, regenerated lines) is not affected."""
from odoo import _, api, models
from odoo.exceptions import UserError
from odoo.http import request

STATE_FIELDS = ('state', 'status')


def _ui_call():
    """(method, model) of the screen request being served, else (None, None)."""
    try:
        params = request and getattr(request, 'params', None) or {}
    except RuntimeError:  # no request bound
        params = {}
    return params.get('method'), params.get('model')


class Base(models.AbstractModel):
    _inherit = 'base'

    # ── what the rule applies to ───────────────────────────────────────────
    @api.model
    def _bn_is_bn_model(self):
        cls = type(self)
        return (not cls._abstract and not cls._transient
                and (cls._original_module or '').startswith('bn_'))

    @api.model
    def _bn_first_state(self):
        """(status field, first value) of a bn document, else (None, None)."""
        if not self._bn_is_bn_model() or 'message_ids' not in self._fields:
            return None, None
        for name in STATE_FIELDS:
            field = self._fields.get(name)
            if field is not None and field.type == 'selection' and field.store:
                selection = field._description_selection(self.env)
                if selection:
                    return name, selection[0][0]
        return None, None

    @api.model
    def _bn_parent_links(self):
        """The links of a bn line to the bn documents it belongs to (deleted
        with them: cascade) that have a first state. A line with a status of
        its own (an instalment, a welfare line) is one too."""
        if not self._bn_is_bn_model():
            return []
        links = []
        for name, field in self._fields.items():
            if (field.type != 'many2one' or not field.store or field.comodel_name == self._name
                    or field.comodel_name not in self.env):
                continue
            Parent = self.env[field.comodel_name]
            if not Parent._bn_first_state()[0]:
                continue
            # a line of it: deleted with it, or listed on it (its one2many)
            if field.ondelete == 'cascade' or any(
                    f.type == 'one2many' and f.comodel_name == self._name and f.inverse_name == name
                    for f in Parent._fields.values()):
                links.append(name)
        return links

    # ── the rule ───────────────────────────────────────────────────────────
    def _bn_check_first_state_delete(self):
        if self.env.su:
            return
        state, first = self._bn_first_state()
        if state:
            label = dict(self._fields[state]._description_selection(self.env)).get(first, first)
            others = self.filtered(lambda r: r[state] != first)
            if others:
                raise UserError(_(
                    'Only a %(model)s in "%(state)s" can be deleted. Not deleted:\n%(records)s',
                    model=self._description, state=label,
                    records='\n'.join('• %s' % r.display_name for r in others)))
        # a line: only while its document is in its first state too
        for link in self._bn_parent_links():
            parents = self.mapped(link)
            parents._bn_check_lines_editable(self._name)

    def _bn_lines_editable_states(self, line_model):
        """States in which lines of `line_model` can still be removed from these
        documents: their first state; a document may add others for one kind of
        line (e.g. the products of a Microfinance application, varied by the HOD
        in HOD Approval)."""
        state, first = self._bn_first_state()
        return (first,)

    def _bn_check_lines_editable(self, line_model=None):
        """The lines of these documents can be removed only in their first state."""
        state, first = self._bn_first_state()
        if not state or self.env.su:
            return
        allowed = self._bn_lines_editable_states(line_model)
        others = self.filtered(lambda r: r[state] not in allowed)
        if others:
            label = dict(self._fields[state]._description_selection(self.env)).get(first, first)
            raise UserError(_(
                'Lines are deleted only while the %(model)s is in "%(state)s": %(records)s.',
                model=self._description, state=label, records=', '.join(others.mapped('display_name'))))

    def unlink(self):
        method, model = _ui_call()
        if method == 'unlink' and model == self._name:
            self._bn_check_first_state_delete()
        return super().unlink()

    def write(self, vals):
        # lines removed from a document's form (Save): only in its first state
        method, model = _ui_call()
        if method in ('web_save', 'write') and model == self._name and self._bn_first_state()[0]:
            for name, value in vals.items():
                field = self._fields.get(name)
                if (field is not None and field.type == 'one2many' and isinstance(value, (list, tuple))
                        and self.env[field.comodel_name]._bn_is_bn_model()
                        and any(isinstance(cmd, (list, tuple)) and cmd and cmd[0] in (2, 3, 5) for cmd in value)):
                    self._bn_check_lines_editable(field.comodel_name)
        return super().write(vals)

    # ── who deletes: who may create it ─────────────────────────────────────
    @api.model
    def check_access_rights(self, operation, raise_exception=True):
        if operation == 'unlink' and not self.env.su and (self._bn_first_state()[0] or self._bn_parent_links()):
            if super().check_access_rights('unlink', raise_exception=False) \
                    or super().check_access_rights('create', raise_exception=False):
                return True
        return super().check_access_rights(operation, raise_exception=raise_exception)

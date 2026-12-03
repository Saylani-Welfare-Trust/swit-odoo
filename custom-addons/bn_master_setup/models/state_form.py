from odoo import api, models

# sub-views inside a form (an inline list of lines and its own form): their
# fields belong to the line model and follow the line's own rules
SUBVIEW_TAGS = ('tree', 'kanban', 'form', 'graph', 'pivot', 'calendar')


class Base(models.AbstractModel):
    """One state rule for every program document's form (Microfinance, Welfare,
    Sadqa e Jariya, Medical Equipment, Donation Home Service...).

    A document declares `_bn_edit_states`, the states its application is
    filled in. Outside them every field of its form is read-only, except the
    fields whose view already says when they can be changed (each approver's
    remarks in their own step, the delivery details at delivery...) and those
    listed in `_bn_always_editable`."""
    _inherit = 'base'

    _bn_edit_states = ()
    _bn_always_editable = ()

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form' and self._bn_edit_states and 'state' in self._fields:
            self._bn_lock_form_fields(arch)
        return arch, view

    @api.model
    def _bn_lock_form_fields(self, arch):
        condition = 'state not in %s' % (list(self._bn_edit_states),)
        sheet = next((s for s in arch.iter('sheet')
                      if not any(a.tag == 'field' for a in s.iterancestors())), None)
        if sheet is None:
            return
        for node in sheet.iter('field'):
            name = node.get('name')
            field = self._fields.get(name)
            if (field is None or field.readonly or node.get('readonly') is not None
                    or name == 'state' or name in self._bn_always_editable
                    or _inside_subview(node, sheet)):
                continue
            node.set('readonly', condition)


def _inside_subview(node, sheet):
    """The node belongs to a line's list / form inside the sheet."""
    parent = node.getparent()
    while parent is not None and parent is not sheet:
        if parent.tag in SUBVIEW_TAGS or parent.tag == 'field':
            return True
        parent = parent.getparent()
    return False

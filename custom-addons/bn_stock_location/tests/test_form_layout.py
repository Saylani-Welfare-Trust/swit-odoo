from lxml import etree

from odoo.tests import TransactionCase, tagged

# visible fields a sheet may hold outside a group: a radio choice, an avatar,
# an HTML / text block or a full-width list, all meant to stand alone
STANDALONE_WIDGETS = {'radio', 'image', 'html', 'web_ribbon'}
STANDALONE_TYPES = {'one2many', 'many2many', 'html', 'binary'}


@tagged('post_install', '-at_install')
class TestFormLayout(TransactionCase):
    """A field added by an inherited view must land where it is read: an xpath
    like (//sheet//field[@name='state'])[1] can hit the hidden field of the
    smart-button box and show the value there with no label (e.g. a Branch /
    Site name at the top of the Medical Equipment form)."""

    def _forms(self):
        views = self.env['ir.ui.view'].search([('type', '=', 'form'), ('mode', '=', 'primary')])
        for view in views:
            xmlid = view.xml_id or ''
            if view.model not in self.env or not (xmlid.startswith('bn_') or view.model.startswith('bn')):
                continue
            arch = self.env[view.model].get_view(view.id, 'form')['arch']
            yield xmlid or view.name, self.env[view.model], etree.fromstring(arch)

    @staticmethod
    def _visible(node):
        return (node.get('invisible') or '').strip() not in ('1', 'True', 'true')

    def test_no_loose_field_in_button_box_or_sheet(self):
        wrong = []
        for name, model, root in self._forms():
            for box in root.xpath("//div[contains(concat(' ', normalize-space(@class), ' '), ' oe_button_box ')]"):
                for field in box.xpath('.//field[not(ancestor::button)]'):
                    if self._visible(field):
                        wrong.append('%s: %s in the smart-button box' % (name, field.get('name')))
            for field in root.xpath('//sheet/field'):
                definition = model._fields.get(field.get('name'))
                if not self._visible(field) or field.get('nolabel') == '1' \
                        or field.get('widget') in STANDALONE_WIDGETS \
                        or (definition and definition.type in STANDALONE_TYPES) \
                        or (definition and definition.type == 'text'):
                    continue
                wrong.append('%s: %s outside a group (no label)' % (name, field.get('name')))
        self.assertFalse(wrong, 'Fields shown where they have no label:\n' + '\n'.join(sorted(set(wrong))))

from odoo import _, models
from odoo.exceptions import ValidationError


class POSConfig(models.Model):
    _inherit = 'pos.config'


    def _check_closing_entries_posted(self):
        """A counter opens a new session only once every closed session's
        journal entry is posted (Accounts check and post it)."""
        Session = self.env['pos.session'].sudo()
        for config in self:
            # cashiers cannot read journal entries: checked as superuser
            draft = Session.search([('config_id', '=', config.id), ('state', '=', 'closed'),
                                    ('move_id.state', '=', 'draft')], order='id')
            if draft:
                raise ValidationError(_(
                    '%(counter)s cannot open a new session: the journal entry of %(sessions)s is not posted yet. '
                    'Please ask Accounts to check and post it.',
                    counter=config.name, sessions=', '.join(draft.mapped('name'))))

    def open_ui(self):
        self._check_closing_entries_posted()
        return super(POSConfig, self).open_ui()

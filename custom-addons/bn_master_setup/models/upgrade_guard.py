import logging

from odoo import models
from odoo.modules.module import adapt_version, get_manifest
from odoo.tools.parse_version import parse_version

_logger = logging.getLogger(__name__)


class IrModuleModule(models.Model):
    _inherit = 'ir.module.module'

    def _bn_outdated_modules(self):
        """Installed bn_* modules whose code is newer than the database: copied
        to the server without being upgraded (-u). Their new columns, views,
        menus and rights are missing, which shows as server errors such as
        "column ... does not exist" or KeyError on a removed model."""
        self.env.cr.execute("SELECT name, latest_version FROM ir_module_module "
                            "WHERE state = 'installed' AND name LIKE 'bn\\_%%'")
        outdated = []
        for name, db_version in self.env.cr.fetchall():
            manifest = get_manifest(name)
            if manifest and parse_version(adapt_version(manifest.get('version', '1.0'))) \
                    > parse_version(db_version or '0'):
                outdated.append(name)
        return sorted(outdated)

    def _register_hook(self):
        super()._register_hook()
        outdated = self._bn_outdated_modules()
        if outdated:
            _logger.error(
                'Database %s is behind the code of %d module(s): upgrade them, or users get server errors '
                '(missing columns, removed models): odoo-bin -d %s -u %s --stop-after-init',
                self.env.cr.dbname, len(outdated), self.env.cr.dbname, ','.join(outdated))

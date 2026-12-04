"""Find what a deployment left half done: code copied, modules not upgraded.

Run on the server, against the database (it only reads):

    odoo-bin shell -c <odoo.conf> -d <database> --no-http < deploy/check_pending_upgrades.py

It lists
  1. installed modules whose code version is newer than the database's
     (their new fields, views, menus and rights are not in the database yet);
  2. stored fields with no column in the database
     (e.g. "column res_company.stop_negative_stock does not exist");
  3. menus / actions / views still pointing to models the code no longer has
     (e.g. KeyError: 'bn.deleted.record');
and prints the one command that fixes all three: upgrade those modules.
"""
from odoo.modules.module import get_manifest, adapt_version
from odoo.tools.parse_version import parse_version

cr = env.cr
outdated = []
for module in env['ir.module.module'].search([('state', '=', 'installed')]):
    manifest = get_manifest(module.name)
    if not manifest:
        continue
    code = adapt_version(manifest.get('version', '1.0'))
    if parse_version(code) > parse_version(module.latest_version or '0'):
        outdated.append((module.name, module.latest_version, code))

missing_columns = []
cr.execute("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = current_schema()")
columns = set(cr.fetchall())
tables = {t for t, _c in columns}
for model in env.registry.values():
    if model._abstract or not model._auto or model._table not in tables:
        continue
    for name, field in model._fields.items():
        if field.store and field.column_type and (model._table, name) not in columns:
            missing_columns.append((model._name, name, field._module))

stale = []
for table, model_name, column in (('ir_act_window', 'ir.actions.act_window', 'res_model'),
                                  ('ir_ui_view', 'ir.ui.view', 'model'),
                                  ('ir_act_server', 'ir.actions.server', 'model_name')):
    cr.execute(f"""SELECT DISTINCT t.{column}, d.module FROM {table} t
                    LEFT JOIN ir_model_data d ON d.model = %s AND d.res_id = t.id
                    WHERE t.{column} IS NOT NULL""", [model_name])
    stale += [(table, m, owner) for m, owner in cr.fetchall() if m not in env.registry]

print('\n== 1. Modules whose code is newer than the database ==')
for name, db, code in outdated:
    print(f'   {name}: database {db} < code {code}')
print('   none' if not outdated else '')
print('== 2. Fields without a column ==')
for model, field, module in missing_columns:
    print(f'   {model}.{field} (module {module})')
print('   none' if not missing_columns else '')
print('== 3. Menus / actions / views of models the code no longer has ==')
for table, model, owner in stale:
    print(f'   {table}: {model} (module {owner or "none: created by hand, delete it"})')
print('   none' if not stale else '')

to_upgrade = sorted({n for n, _db, _c in outdated} | {m for _mo, _f, m in missing_columns if m}
                    | {owner for _t, _m, owner in stale if owner})
if to_upgrade:
    print('\nFix: stop the server, back up the database, then run\n')
    print(f'   odoo-bin -c <odoo.conf> -d {cr.dbname} -u {",".join(to_upgrade)} --stop-after-init\n')
    print('then start the server and hard-refresh the browsers (Ctrl+Shift+R).')
else:
    print('\nThe database matches the code.')

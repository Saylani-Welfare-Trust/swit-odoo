"""The fixed records the rider flows use: the Counterfeit / Foreign Currency
donors put on the POS order and the Counterfeit / Foreign Currency 'riders'
of the collections made from those notes.

Each is found once by its name (as before), then kept under an xml id: after
that a rename no longer loses it, and a donor whose name merely contains
"Counterfeit" is not picked up.
"""

SPECIAL = {
    'counterfeit_donor': ('res.partner', [('name', 'ilike', 'Counterfeit')], None),
    'foreign_currency_donor': ('res.partner', [('name', 'ilike', 'Foreign Currency Donor')], None),
    'counterfeit_rider': ('hr.employee', [('name', '=', 'Counterfeit')], {'name': 'Counterfeit'}),
    'foreign_currency_rider': ('hr.employee', [('name', '=', 'Foreign Currency')], {'name': 'Foreign Currency'}),
}


def special_record(env, key):
    """The record of ``key`` (empty when a donor is not set up yet)."""
    model, domain, create_vals = SPECIAL[key]
    xmlid = 'bn_rider_shift.%s' % key
    record = env.ref(xmlid, raise_if_not_found=False)
    if record and record._name == model and record.sudo().exists():
        return record.sudo()
    # an xml id left without its record (deleted): found again by name below
    env['ir.model.data'].sudo().search([('module', '=', 'bn_rider_shift'), ('name', '=', key)]).unlink()
    Model = env[model].sudo()
    record = Model.search(domain, order='id', limit=1)
    if not record and create_vals:
        record = Model.create(dict(create_vals))  # create() fills in resource_id: never on the shared dict
    if record:
        env['ir.model.data'].sudo().create({
            'module': 'bn_rider_shift', 'name': key, 'model': model, 'res_id': record.id, 'noupdate': True})
    return record

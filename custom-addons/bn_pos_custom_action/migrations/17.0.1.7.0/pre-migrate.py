import logging

_logger = logging.getLogger(__name__)

# fields that moved from this module to the module of their program:
# (model, field) -> new module
MOVED_FIELDS = {
    ('pos.order', 'qurbani'): 'bn_qurbani',
    ('pos.order', 'pos_cheque_order_id'): 'bn_pos_cheque',
    ('res.company', 'medical_equipment_security_depsoit_product'): 'bn_medical_equipment',
    ('res.company', 'welfare_product'): 'bn_welfare',
    ('res.company', 'donation_home_service_product'): 'bn_donation_home_service',
}


def migrate(cr, version):
    """Program fields defined here move to their own module. Their external
    ids go to that module first: the upgrade removes the fields this module no
    longer defines (and their column, so the stored values), unless another
    module holds them too."""
    for (model, field), module in MOVED_FIELDS.items():
        cr.execute("SELECT 1 FROM ir_module_module WHERE name = %s AND state IN ('installed', 'to upgrade')", [module])
        if not cr.fetchone():
            continue
        name = 'field_%s__%s' % (model.replace('.', '_'), field)
        cr.execute("SELECT 1 FROM ir_model_data WHERE module = %s AND name = %s", [module, name])
        if cr.fetchone():
            # the module already holds it: this module's id only goes
            cr.execute("DELETE FROM ir_model_data WHERE module = 'bn_pos_custom_action' AND name = %s", [name])
        else:
            cr.execute("UPDATE ir_model_data SET module = %s WHERE module = 'bn_pos_custom_action' AND name = %s",
                       [module, name])
        if cr.rowcount:
            _logger.info("Field %s.%s moved to %s", model, field, module)

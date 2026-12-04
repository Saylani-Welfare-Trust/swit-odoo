def migrate(cr, version):
    """The combo models are gone; Odoo keeps the tables of removed models, so drop them."""
    cr.execute("DROP TABLE IF EXISTS microfinance_combo_line CASCADE")
    cr.execute("DROP TABLE IF EXISTS microfinance_combo CASCADE")

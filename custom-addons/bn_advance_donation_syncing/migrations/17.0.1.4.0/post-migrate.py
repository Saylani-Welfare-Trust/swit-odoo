def migrate(cr, version):
    """The donation line an application was funded from moves onto its product
    line (created by bn_microfinance's migration)."""
    cr.execute("""SELECT 1 FROM information_schema.columns
                   WHERE table_name = 'microfinance' AND column_name = 'advance_donation_line_id'""")
    if not cr.fetchone():
        return
    cr.execute("""
        UPDATE microfinance_product_line l
           SET advance_donation_line_id = m.advance_donation_line_id
          FROM microfinance m
         WHERE l.microfinance_id = m.id
           AND m.advance_donation_line_id IS NOT NULL
           AND l.advance_donation_line_id IS NULL
           AND l.advance_donation_id IS NOT NULL
    """)

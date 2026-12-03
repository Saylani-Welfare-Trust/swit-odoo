def migrate(cr, version):
    """Keep each application's product and advance donation before they become
    computed from the new product lines (post-migrate creates the lines)."""
    cr.execute("""
        CREATE TABLE IF NOT EXISTS bn_mf_product_premig AS
        SELECT id, product_id, advance_donation_id, advance_donation_amount
          FROM microfinance WHERE product_id IS NOT NULL
    """)

def migrate(cr, version):
    """Plans made before Planning Modes: record the mode of their program."""
    cr.execute("""
        UPDATE monthly_planning mp
           SET planning_mode = pp.planning_mode
          FROM planning_program pp
         WHERE mp.program_id = pp.id
           AND mp.planning_mode IS NULL
    """)

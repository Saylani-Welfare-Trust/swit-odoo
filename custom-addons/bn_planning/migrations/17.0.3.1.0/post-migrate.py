"""The Planning Dashboard is now an OWL screen reading planning.dashboard (an
abstract model): the table of the old form dashboard goes."""


def migrate(cr, version):
    cr.execute("DROP TABLE IF EXISTS planning_dashboard CASCADE")

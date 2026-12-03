"""The table of Delete with Remarks (its model is gone), once its documents
were dealt with by post-migrate."""


def migrate(cr, version):
    if version:
        cr.execute('DROP TABLE IF EXISTS bn_deleted_record CASCADE')

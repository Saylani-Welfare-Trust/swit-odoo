import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Collections marked Pending whose key already came back: Key Returned
    (they were left Pending and counted as pending on the dashboard)."""
    cr.execute("""
        UPDATE rider_collection c
           SET state = 'key_returned'
          FROM key_issuance i
         WHERE i.rider_collection_id = c.id
           AND i.state = 'returned'
           AND c.state = 'pending'
    """)
    _logger.info('Rider collections moved from Pending to Key Returned: %s', cr.rowcount)

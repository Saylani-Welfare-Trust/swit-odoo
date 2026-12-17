import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Donations in kind sent back by "Not Delivered" before it marked them:
    the Draft ones whose last status change was Delivered -> Draft are marked
    Returned, on that date. The truck and the location they were not delivered
    to were not kept, so those stay empty."""
    cr.execute("""
        UPDATE donation_in_kind d
           SET not_delivered = TRUE,
               not_delivered_date = t.date
          FROM (
                SELECT DISTINCT ON (m.res_id) m.res_id, m.date, v.old_value_char, v.new_value_char
                  FROM mail_tracking_value v
                  JOIN mail_message m ON m.id = v.mail_message_id
                  JOIN ir_model_fields f ON f.id = v.field_id
                 WHERE m.model = 'donation.in.kind'
                   AND f.model = 'donation.in.kind'
                   AND f.name = 'state'
              ORDER BY m.res_id, m.id DESC
               ) t
         WHERE d.id = t.res_id
           AND d.state = 'draft'
           AND d.not_delivered IS NOT TRUE
           AND t.old_value_char = 'Delivered'
           AND t.new_value_char = 'Draft'
    """)
    _logger.info("Donation In Kind: %s returned (Not Delivered) records marked", cr.rowcount)

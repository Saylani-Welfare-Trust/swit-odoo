{
    'name': 'Delete with Remarks',
    'version': '17.0.1.0.0',
    'category': 'BytesNode/Delete with Remarks',
    'summary': 'Documents of the BytesNode modules are deleted with remarks, kept and restorable',
    'description': """
Delete with Remarks
===================
A document of the BytesNode modules (every bn model with a chatter) is not
removed when it is deleted from the screens:

* Delete asks for remarks; nothing is deleted without them.
* The document is hidden everywhere (lists, searches, reports, pickers) and
  kept: the remarks, who and when are posted in its chatter and listed in
  Settings > Technical > Deleted Records.
* The document's own rules still apply (e.g. a confirmed document that
  cannot be deleted still cannot be).
* "Restore Deleted Records" users (Settings administrators) restore it.


Deleting such a document straight from the screens' RPC (without remarks) is
refused. What the programs themselves delete (e.g. clean-ups) is not
affected.
""",
    'author': 'Syed Owais Noor',
    'website': 'https://bytesnode.com',
    'license': 'LGPL-3',
    'depends': ['mail', 'web'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'views/deleted_record_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'bn_soft_delete/static/src/**/*',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': True,
}

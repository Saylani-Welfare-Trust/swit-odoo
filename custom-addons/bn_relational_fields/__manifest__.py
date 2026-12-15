{
    'name': 'Relational Fields Lock',
    'version': '17.0.1.0.0',
    'summary': 'Many2one / many2many fields: no Create, no Create and Edit, no Open, in every view',
    'author': 'Syed Owais Noor',
    'website': 'https://bytesnode.com',
    'license': 'LGPL-3',
    'category': 'BytesNode/Relational Fields Lock',
    'depends': ['web', 'base_setup'],
    'data': [
        'views/res_config_settings.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'bn_relational_fields/static/src/**/*',
        ],
        'web.qunit_suite_tests': [
            'bn_relational_fields/static/tests/**/*',
        ],
    },
    'installable': True,
    'application': False,
}

{
    'name': 'POS Customization',
    'version': '17.0.1.3.14',
    'author': 'Syed Owais Noor',
    'website': 'https://bytesnode.com',
    'license': 'LGPL-3',
    'category': 'BytesNode/POS Customization',
    'depends': [
        'bn_analytic_account_customization',
        'bn_pos_custom_action',
        'contacts',
    ],
    'data': [
        'security/group.xml',
        'security/record_rule.xml',
        'security/ir.model.access.csv',
        'data/cron.xml',
        'views/pos_order_trace.xml',

        'views/pos_assets_index.xml',
        'views/res_company.xml',
        'views/res_config_settings.xml',
    ],
    'auto_install': False,
    'application': False,
    'assets': {
        'point_of_sale._assets_pos': [
            'bn_pos_customization/static/src/override/app/**/*',
            'bn_pos_customization/static/src/override/screens/**/*',
            'bn_pos_customization/static/src/override/models/**/*',
            'bn_pos_customization/static/src/offline/**/*',
            'bn_pos_customization/static/src/scss/*',
            'bn_pos_customization/static/src/css/*',
        ],
    }
}
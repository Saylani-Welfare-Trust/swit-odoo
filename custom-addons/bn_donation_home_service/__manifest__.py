{
    'name': 'Donation Home Service',
    'version': '17.0.1.3.12',
    'author': 'Syed Owais Noor',
    'website': 'https://bytesnode.com',
    'license': 'LGPL-3',
    'category': 'BytesNode/Donation Home Service',
    'depends': ['bn_stock_location', 
        'bn_pos_custom_action',
        'bn_import_donation',
    ],
    'data': [
        'security/group.xml',
        'security/ir.model.access.csv', 'security/analytic_scope_rule.xml',
        
        'data/server_action.xml',
        'data/sequence.xml',
        'data/stock_location.xml',
        'data/stock_picking_type.xml',
        
        'reports/donation_home_service_report.xml',
        
        'views/donation_home_service.xml',
        'views/product_template.xml',
        'views/product_product.xml',
        'views/res_company.xml',
        'data/program_types.xml',
        'views/pos_link_views.xml',
        'views/search_views.xml',
        'views/search_filters.xml',
        'views/node_views.xml',
        'security/node_rules.xml',
    ],
    'auto_install': False,
    'application': False,
    'assets': {
        'point_of_sale._assets_pos': [
            'bn_donation_home_service/static/src/app/**/*',
            'bn_donation_home_service/static/src/screens/*',
        ],
    },
}
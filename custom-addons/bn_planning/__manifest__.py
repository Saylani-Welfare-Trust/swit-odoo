{
    'name': 'Planning',
    'version': '17.0.5.0.0',
    'summary': 'Location Plan app: goods plans per location and program, filled from what the program used '
               'there before; Planning app: consolidated by the Manager per program, '
               'approved by the Manager and the HOD, transferred to the locations; '
               'Cash Forecast of the cash the programs have promised',
    'author': 'Syed Owais Noor',
    'website': 'http://bytesnode.com',
    'license': 'LGPL-3',
    'category': 'BytesNode/Planning',
    'depends': [
        'bn_master_setup',
        'bn_stock_location',
        'mail',
        'product',
        'purchase_requisition',
    ],
    'data': [
        'security/planning_security.xml',
        'security/ir.model.access.csv',
        'security/node_rules.xml',

        'data/stock_location.xml',
        'data/ir_cron.xml',
        'data/program_types.xml',
        'data/planning_program_data.xml',

        'views/monthly_planning_views.xml',
        'views/planning_dashboard_views.xml',
        'views/planning_config_views.xml',
        'views/cash_forecast_views.xml',

        'wizard/import_monthly_planning_wizard_views.xml',
        'wizard/purchase_request_wizard.xml',
        'wizard/reset_wizard_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'bn_planning/static/src/scss/planning_dashboard.scss',
            'bn_planning/static/src/js/planning_dashboard.js',
            'bn_planning/static/src/xml/planning_dashboard.xml',
        ],
    },
    'auto_install': False,
    'application': True,
}

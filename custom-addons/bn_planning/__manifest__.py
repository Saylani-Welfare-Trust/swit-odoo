{
    'name': 'Planning',
    'version': '17.0.3.2.0',
    'summary': 'Goods plans per location from the program forecast, consolidated per program, '
               'approved by the Manager and the HOD, transferred to the locations; cash forecast',
    'author': 'Syed Owais Noor',
    'website': 'http://bytesnode.com',
    'license': 'LGPL-3',
    'category': 'BytesNode/Planning',
    'depends': [
        'bn_stock_location',
        'mail',
        'product',
        'bn_kitchen',
        'hr',
        'purchase_requisition',
        # plans and program lines deleted with remarks leave the plans
        # the programs that plan themselves (adapters in models/sources.py)
        'bn_welfare',
        'bn_advance_donation',
        'bn_sadqa_e_jariya',
        'bn_medical_equipment',
        'bn_microfinance',
    ],
    'data': [
        'security/planning_security.xml',
        'security/ir.model.access.csv',
        'security/node_rules.xml',

        'data/stock_location.xml',
        'data/planning_program_data.xml',
        'data/ir_cron.xml',
        'data/program_types.xml',

        'views/monthly_planning_views.xml',
        'views/planning_line_views.xml',
        'views/planning_dashboard_views.xml',
        'views/planning_config_views.xml',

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

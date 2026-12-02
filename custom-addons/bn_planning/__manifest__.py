{
    'name': 'Planning',
    'version': '17.0.2.1.0',
    'summary': 'Daily, weekly and monthly plans per Branch / Site: the programs plan themselves, '
               'planners add the rest; approvals, goods shortfall, cash forecast, planned vs actual',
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
        'bn_soft_delete',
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
    'auto_install': False,
    'application': True,
}

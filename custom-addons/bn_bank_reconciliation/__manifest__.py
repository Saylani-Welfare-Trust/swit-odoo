{
    'name': 'Bank Reconciliation',
    'version': '17.0.1.1.10',
    'description': 'Bank Reconciliation Module for Odoo',
    'summary': 'Manage bank reconciliations',
    'author': 'Syed Owais Noor',
    'website': 'https://bytesnode.com',
    'license': 'LGPL-3',
    'category': 'BytesNode/Bank Reconciliation',
    'depends': [
        'base_accounting_kit',
        'bn_master_setup',
    ],
    'data': [
        'security/groups.xml',
        'security/ir.model.access.csv',
        
        'data/sequence.xml',
        'data/header_types.xml',
        
        'views/bank_reconciliation_master.xml',
        'views/bank_reconciliation_transaction.xml',
        'views/bank_reconciliation_reconciled.xml',
        'views/account_move.xml',
        'views/menu.xml',
        'views/bank_statement_header_type.xml',
        'views/bank_statement_config.xml',
        
        'wizards/reconcile_wizard.xml',
        'wizards/multi_match_wizard.xml',
        'wizards/import_bank_statement.xml',
        'views/search_views.xml',
        'views/search_filters.xml',
        'views/chatter_forms.xml',
    ],
    'auto_install': False,
    'application': True,
}
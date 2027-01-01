{
    'name': 'Procurement Finance & Treasury',
    'version': '17.0.1.4.5',
    'author': 'BytesNode',
    'website': 'http://bytesnode.com',
    'license': 'LGPL-3',
    'category': 'BytesNode/Purchase Customization',
    'summary': 'Finance confirmation and Treasury forwarding gate for vendor bills, '
               'before payment can be registered; draft vendor advance payments from '
               'Purchase Order Payment Terms',
    'depends': [
        'account',
        'purchase',
        'base_accounting_kit',
        'bn_master_setup',
        # receipt_picking_ids (the GRNs of a bill), used by grn_ids and grn_reference
        'bn_inventory_customization',
    ],
    'data': [
        'security/group_category.xml',
        'security/group.xml',
        'security/ir.model.access.csv',
        'security/ir_rule.xml',
        
        'data/payment_term_data.xml',
        'data/account_payment_method_data.xml',
        
        'views/account_move_views.xml',
        'views/account_payment_term_views.xml',
        'views/account_payment_views.xml',
        'views/account_payment_register_views.xml',
        'views/purchase_order_views.xml',
        
        'wizard/bulk_bill_date_reference.xml',
    ],
    'installable': True,
    'auto_install': False,
    'application': False,
    'assets': {
        'web.assets_backend': [
            'bn_procurement_finance/static/src/js/bill_delete.js',
        ],
    },
}

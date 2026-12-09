{
    'name': 'Access Right',
    'version': '17.0.1.1.2',
    'author': 'Syed Owais Noor',
    'website': 'https://bytesnode.com',
    'license': 'LGPL-3',
    'category': 'BytesNode/Access Right',
    'depends': [
        # contacts / base_install_request: their menus are changed in
        # views/menu.xml, so they must load before this module
        'contacts',
        'base_install_request',
        'hr_attendance',
        'spreadsheet_dashboard',
        'account',
        'hr_expense',
        'stock',
        'point_of_sale',
        'purchase',
        'sale',
        'mrp',
    ],
    'data': [
        'data/ir_module_category.xml',
        'security/groups.xml',
        'security/access_right.xml',
        'security/ir.model.access.csv',
        'views/chatter.xml',
        'views/menu.xml',
    ],
    'auto_install': False,
    'application': False,
}
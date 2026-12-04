{
    'name': 'SMS & WhatsApp Integration',
    'version': '17.0.1.3.0',
    'author': 'Labeeb Farooq',
    'website': 'https://bytesnode.com',
    'license': 'LGPL-3',
    'category': 'BytesNode/SMS & WhatsApp Integration',
    'depends': [
        'base',
        'bn_profile_management',
        'bn_pos_order',
        'bn_pos_customization',
    ],
    'data': [
        'security/ir.model.access.csv',
        'data/ir_cron.xml',
        'views/res_partner.xml',
        'views/pos_order.xml',
        'views/res_config_settings.xml',
    ],
    'assets': {
        'point_of_sale._assets_pos': [  
            'bn_sms_whatsapp/static/src/js/payment_screen.js',
        ],
    },
    'auto_install': False,
    'application': False,
}
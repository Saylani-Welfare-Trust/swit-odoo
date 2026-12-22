{
    'name': 'Medical Prescription Billing',
    'version': '1.25',
    'summary': 'One Medical & Health counter: paid till with a doctor, prescription approved on stock, then its bill',
    'description': """
Flow on a Medical & Health POS counter:

1. Select the patient and the product, Approve, choose the doctor of that product, take the payment: a till is made and a draft prescription is created with the product as its Category.
2. Prescriptions: the doctor or a Medical & Health user adds the products and approves (always refused when a product's on hand quantity is 0 or less).
   The buttons beside Patient open the patient's previous prescriptions and the referrals.
   A draft can be referred to another doctor (Refer), for one of the products they are listed on (its new Category): it becomes theirs, and the doctor who referred it no longer sees it.
   They prescribe it themselves, or return it with their remarks (e.g. after an MRI or an X-Ray): the doctor who referred it sees it again and completes it.
3. Counter: the approved prescription loads for the patient and is billed.
   The bill delivers its products at once from the prescription's Location (validated: the stock valuation
   is posted, and the closing of the session books their cost); its refunds go back to the counter's stock.
""",
    'author': 'BytesNode',
    'website': 'https://bytesnode.com/',
    'license': 'LGPL-3',
    'category': 'BytesNode/Medical & Health',
    'depends': ['bn_stock_location',
        'bn_master_setup',
        'bn_medical_pos',
        'bn_pos_order',
    ],
    'data': [
        'security/ir.model.access.csv', 'security/analytic_scope_rule.xml',
        'security/record_rule.xml',

        'data/sequence.xml',

        'views/medical_doctor.xml',
        'views/pos_category.xml',
        'views/previous_prescriptions.xml',
        'wizards/medical_prescription_refer.xml',
        'wizards/medical_prescription_return.xml',
        'views/medical_prescription.xml',
        'views/pos_order.xml',
        'views/patient.xml',
        'views/search_filters.xml',
        'views/node_views.xml',
        'security/node_rules.xml',
    ],
    'auto_install': False,
    'application': False,
    'assets': {
        'point_of_sale._assets_pos': [
            'bn_medical_prescription/static/src/app/**/*',
        ],
    },
}

{
    'name': 'Delete in First State',
    'version': '17.0.2.0.0',
    'category': 'BytesNode/Delete in First State',
    'summary': 'Documents of the BytesNode modules are deleted only in their first state (Draft)',
    'description': """
Delete in First State
=====================
Replaces "Delete with Remarks" (documents are deleted for real again):

* A document of the BytesNode modules (with a chatter and a status) is
  deleted only in its first state (Draft for most), by the users who may
  create it.
* Its lines are deleted (from a list, or removed from its form) only while
  it is in its first state.
* Upgrading from "Delete with Remarks": the documents deleted with remarks
  are deleted for real (archived when they cannot be), listed in the log.
""",
    'author': 'Syed Owais Noor',
    'website': 'https://bytesnode.com',
    'license': 'LGPL-3',
    'depends': ['mail', 'web'],
    'data': [],
    'installable': True,
    'application': False,
    'auto_install': True,
}

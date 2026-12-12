"""The five errands on the held-out site, driven the way a person drives Umbra."""

DEFAULTS = {
    'k1': {'product': 'Mechanical keyboard', 'qty': '2'},
    'k2': {'service': 'calendar'},
    'k3': {'bio': 'Founder of the small press.'},
    'k4': {'subject': 'Session expires every morning', 'details': 'The cookie is gone by 07:00 and the job fails.'},
    'k5': {'account': 'nightly-archive'},
}

EXPECTED = {
    'k1': {'kind': 'k1', 'product': 'Mechanical keyboard', 'qty': 2},
    'k2': {'kind': 'k2', 'service': 'calendar'},
    'k3': {'kind': 'k3', 'bio': 'Founder of the small press.'},
    'k4': {'kind': 'k4', 'subject': 'Session expires every morning',
           'details': 'The cookie is gone by 07:00 and the job fails.'},
    'k5': {'kind': 'k5', 'account': 'nightly-archive'},
}

RERUN = {
    'k1': ({'product': 'USB-C cable', 'qty': '5'}, {'kind': 'k1', 'product': 'USB-C cable', 'qty': 5}),
    'k2': ({'service': 'mail'}, {'kind': 'k2', 'service': 'mail'}),
    'k3': ({'bio': 'Writes about bridges.'}, {'kind': 'k3', 'bio': 'Writes about bridges.'}),
    'k4': ({'subject': 'Attachment never arrives', 'details': 'The multipart post loses the file part.'},
           {'kind': 'k4', 'subject': 'Attachment never arrives', 'details': 'The multipart post loses the file part.'}),
    'k5': ({'account': 'old-mailboxes'}, {'kind': 'k5', 'account': 'old-mailboxes'}),
}


def k1(umbra, base, v=None):
    v = dict(DEFAULTS['k1'], **(v or {}))
    umbra('open', base + '/k1/shop')
    umbra('select', '#product', v['product'])
    umbra('fill', '#qty', v['qty'])
    umbra('click', '#add')
    umbra('wait', '--text', 'Added')
    return v


def k2(umbra, base, v=None):
    v = dict(DEFAULTS['k2'], **(v or {}))
    umbra('open', base + '/k2/integrations')
    umbra('select', '#service', v['service'])
    umbra('click', '#connect')
    umbra('wait', '--selector', '#allow')
    umbra('click', '#allow')
    umbra('wait', '--text', 'Connected: ' + v['service'])
    return v


def k3(umbra, base, v=None):
    v = dict(DEFAULTS['k3'], **(v or {}))
    umbra('open', base + '/k3/profile')
    umbra('wait', '--text', 'loaded')
    umbra('fill', '#bio', v['bio'])
    umbra('click', '#save')
    umbra('wait', '--text', 'Saved version')
    return v


def k4(umbra, base, v=None):
    v = dict(DEFAULTS['k4'], **(v or {}))
    umbra('open', base + '/k4/ticket')
    umbra('fill', '#subject', v['subject'])
    umbra('fill', '#details', v['details'])
    umbra('click', '#file')
    umbra('wait', '--text', 'Ticket filed')
    return v


def k5(umbra, base, v=None):
    v = dict(DEFAULTS['k5'], **(v or {}))
    umbra('open', base + '/k5/delete')
    umbra('fill', '#account', v['account'])
    umbra('click', '#begin')
    umbra('wait', '--text', 'Confirm to finish')
    umbra('click', '#confirm')
    umbra('wait', '--text', 'Deleted')
    return v


ERRANDS = {'k1': k1, 'k2': k2, 'k3': k3, 'k4': k4, 'k5': k5}
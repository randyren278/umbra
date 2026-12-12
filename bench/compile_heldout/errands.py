#!/usr/bin/env python3
"""The five errands as a person drives Umbra: open the page, fill the fields, click, wait for the
page to say it worked. Values are keyed by the field's `name` (or its `id` when it has none), so a
rerun is the same errand with different input.

EXPECTED is the ledger entry the default values must leave, and RERUN is the other input for each
errand together with the entry it must leave.
"""

DEFAULTS = {
    'h1': {'bio': 'Runs the night shift at the depot.'},
    'h2': {'subject': 'Missing pallet', 'message': 'Pallet 7 never arrived on Tuesday.'},
    'h3': {'sku': 'MUG-12', 'qty': 2},
    'h4': {'lang': 'fr'},
    'h5': {'item': 'mug', 'qty': 3, 'address': '12 Dock Street, Rotterdam'},
}

EXPECTED = {
    'h1': {'kind': 'h1', 'bio': DEFAULTS['h1']['bio']},
    'h2': {'kind': 'h2', **DEFAULTS['h2']},
    'h3': {'kind': 'h3', **DEFAULTS['h3']},
    'h4': {'kind': 'h4', **DEFAULTS['h4']},
    'h5': {'kind': 'h5', **DEFAULTS['h5']},
}

RERUN = {
    'h1': ({'bio': 'Left at six, back at nine.'}, {'kind': 'h1', 'bio': 'Left at six, back at nine.'}),
    'h2': ({'subject': 'Wrong label', 'message': 'Box 12 is labelled for box 13.'},
           {'kind': 'h2', 'subject': 'Wrong label', 'message': 'Box 12 is labelled for box 13.'}),
    'h3': ({'sku': 'NOTE-3', 'qty': 5}, {'kind': 'h3', 'sku': 'NOTE-3', 'qty': 5}),
    'h4': ({'lang': 'de'}, {'kind': 'h4', 'lang': 'de'}),
    'h5': ({'item': 'notebook', 'qty': 1, 'address': '4 Kaai Street, Antwerp'},
           {'kind': 'h5', 'item': 'notebook', 'qty': 1, 'address': '4 Kaai Street, Antwerp'}),
}


def h1(umbra, base, v=None):
    v = {**DEFAULTS['h1'], **(v or {})}
    umbra('open', f'{base}/h1/profile')
    umbra('fill', '#bio', v['bio'])
    umbra('click', '#save')
    umbra('wait', '--text', 'Profile saved')


def h2(umbra, base, v=None):
    v = {**DEFAULTS['h2'], **(v or {})}
    umbra('open', f'{base}/h2/contact')
    umbra('fill', 'input[name=subject]', v['subject'])
    umbra('fill', 'textarea[name=message]', v['message'])
    umbra('click', 'button[type=submit]')
    umbra('wait', '--text', 'Message sent')


def h3(umbra, base, v=None):
    v = {**DEFAULTS['h3'], **(v or {})}
    umbra('open', f'{base}/h3/order')
    umbra('fill', '#sku', v['sku'])
    umbra('fill', '#qty', str(v['qty']))
    umbra('click', '#buy')
    umbra('wait', '--text', 'Order placed')


def h4(umbra, base, v=None):
    v = {**DEFAULTS['h4'], **(v or {})}
    umbra('open', f'{base}/h4/preferences')
    umbra('wait', '--text', 'api session ready')
    umbra('select', '#lang', v['lang'])
    umbra('click', '#apply')
    umbra('wait', '--text', 'Preferences saved')


def h5(umbra, base, v=None):
    v = {**DEFAULTS['h5'], **(v or {})}
    umbra('open', f'{base}/h5/checkout')
    umbra('fill', '#item', v['item'])
    umbra('fill', '#qty', str(v['qty']))
    umbra('click', '#next')
    umbra('wait', '--js', "!document.getElementById('shipStep').hidden")
    umbra('fill', '#address', v['address'])
    umbra('click', '#ship')
    umbra('wait', '--js', "!document.getElementById('placeStep').hidden")
    umbra('click', '#place')
    umbra('wait', '--text', 'Order placed')


ERRANDS = {'h1': h1, 'h2': h2, 'h3': h3, 'h4': h4, 'h5': h5}
"""The five errands, driven the way a person drives Umbra: open, fill, click, wait.

`umbra` is any callable taking command words; the harness may wrap it to add --tab or --timeout.
"""


def g1(umbra, base, v=None):
    nickname = (v or {}).get('nickname', 'ada')
    umbra('open', base + '/g1/settings')
    umbra('fill', '#nickname', nickname)
    umbra('click', '#save')
    umbra('wait', '--text', 'saved')


def g2(umbra, base, v=None):
    title = (v or {}).get('title', 'Weekly notes')
    umbra('open', base + '/g2/doc')
    umbra('fill', '#title', title)
    umbra('click', '#rename')
    umbra('wait', '--text', 'saved')


def g3(umbra, base, v=None):
    text = (v or {}).get('text', 'ship the held-out site')
    umbra('open', base + '/g3/notes')
    umbra('wait', '--js', '!document.getElementById("add").disabled')
    umbra('fill', '#text', text)
    umbra('click', '#add')
    umbra('wait', '--text', 'saved')


def g4(umbra, base, v=None):
    v = v or {}
    umbra('open', base + '/g4/rsvp')
    umbra('select', '#event', v.get('event', 'launch'))
    umbra('click', '#load')
    umbra('wait', '--selector', 'input[name="guests"]')
    umbra('fill', 'input[name="guests"]', v.get('guests', '2'))
    umbra('click', 'button[type="submit"]')
    umbra('wait', '--text', 'You are on the list')


def g5(umbra, base, v=None):
    v = v or {}
    umbra('open', base + '/g5/transfer')
    umbra('wait', '--js', '!document.getElementById("send").disabled')
    umbra('fill', '#to', v.get('to', 'grace'))
    umbra('fill', '#amount', v.get('amount', '25'))
    umbra('click', '#send')
    umbra('wait', '--text', 'saved')


ERRANDS = {'g1': g1, 'g2': g2, 'g3': g3, 'g4': g4, 'g5': g5}

DEFAULT = {
    'g1': {'kind': 'g1', 'nickname': 'ada'},
    'g2': {'kind': 'g2', 'title': 'Weekly notes'},
    'g3': {'kind': 'g3', 'text': 'ship the held-out site'},
    'g4': {'kind': 'g4', 'event': 'launch', 'guests': 2},
    'g5': {'kind': 'g5', 'to': 'grace', 'amount': 25},
}

RERUN = {
    'g1': ({'nickname': 'grace'}, {'kind': 'g1', 'nickname': 'grace'}),
    'g2': ({'title': 'Held-out site'}, {'kind': 'g2', 'title': 'Held-out site'}),
    'g3': ({'text': 'milk and batteries'}, {'kind': 'g3', 'text': 'milk and batteries'}),
    'g4': ({'event': 'retro', 'guests': '3'}, {'kind': 'g4', 'event': 'retro', 'guests': 3}),
    'g5': ({'to': 'hopper', 'amount': '42'}, {'kind': 'g5', 'to': 'hopper', 'amount': 42}),
}
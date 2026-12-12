"""The five errands, driven the way a person drives Umbra: open the page, fill, select, click, wait.

DEFAULTS are the values the first run types; EXPECTED is the ledger entry that must follow. RERUN
gives, per errand, other values keyed by the name of the field each one is typed into (its id when it
has no name) and the ledger entry that run must produce.
"""

DEFAULTS = {
    'y1': {'title': 'Signal swap', 'body': 'Northbound held for twenty minutes.'},
    'y2': {'title': 'Platform 4 display is blank', 'body': 'Since 06:12 the board shows nothing.'},
    'y3': {'note[title]': 'Depot roster', 'note[body]': 'Weekend cover still unassigned.', 'note[meta][priority]': 'high'},
    'y4': {'location': 'northeurope', 'retentionDays': '90', 'owner': 'night-crew'},
    'y5': {'holder': 'R. Chen', 'seat': 'B-7'},
}

EXPECTED = {
    'y1': {'kind': 'y1', 'action': 'save_note', 'title': 'Signal swap', 'body': 'Northbound held for twenty minutes.'},
    'y2': {'kind': 'y2', 'title': 'Platform 4 display is blank', 'body': 'Since 06:12 the board shows nothing.'},
    'y3': {'kind': 'y3', 'title': 'Depot roster', 'body': 'Weekend cover still unassigned.', 'priority': 'high'},
    'y4': {'kind': 'y4', 'location': 'northeurope', 'retentionDays': 90, 'owner': 'night-crew'},
    'y5': {'kind': 'y5', 'seat': 'B-7', 'holder': 'R. Chen'},
}

FIELDS = {
    'y1': {'title': ('fill', 'input[name="title"]'), 'body': ('fill', 'textarea[name="body"]')},
    'y2': {'title': ('fill', 'input[name="title"]'), 'body': ('fill', 'textarea[name="body"]')},
    'y3': {'note[title]': ('fill', 'input[name="note[title]"]'), 'note[body]': ('fill', 'textarea[name="note[body]"]'),
           'note[meta][priority]': ('select', 'select[name="note[meta][priority]"]')},
    'y4': {'location': ('fill', 'input[name="location"]'), 'retentionDays': ('fill', 'input[name="retentionDays"]'),
           'owner': ('fill', 'input[name="owner"]')},
    'y5': {'holder': ('fill', 'input[name="holder"]'), 'seat': ('select', 'select[name="seat"]')},
}

RERUN = {
    'y1': ({'title': 'Points failure', 'body': 'Points 12 to 15 are locked out.'},
           {'kind': 'y1', 'action': 'save_note', 'title': 'Points failure', 'body': 'Points 12 to 15 are locked out.'}),
    'y2': ({'title': 'Escape lights dim', 'body': 'The escape lights fade after ten minutes.'},
           {'kind': 'y2', 'title': 'Escape lights dim', 'body': 'The escape lights fade after ten minutes.'}),
    'y3': ({'note[title]': 'Handover notes', 'note[body]': 'Two cleaners short on Saturday.', 'note[meta][priority]': 'low'},
           {'kind': 'y3', 'title': 'Handover notes', 'body': 'Two cleaners short on Saturday.', 'priority': 'low'}),
    'y4': ({'location': 'westus2', 'retentionDays': '14', 'owner': 'day-shift'},
           {'kind': 'y4', 'location': 'westus2', 'retentionDays': 14, 'owner': 'day-shift'}),
    'y5': ({'holder': 'M. Okafor', 'seat': 'A-2'},
           {'kind': 'y5', 'seat': 'A-2', 'holder': 'M. Okafor'}),
}


def _fill(umbra, kind, v):
    for name, (how, selector) in FIELDS[kind].items():
        umbra(how, selector, v[name])


def _done(umbra, text):
    umbra('wait', '--js', f"document.getElementById('out').textContent === {text!r}")


def y1(umbra, base, v=None):
    v = {**DEFAULTS['y1'], **(v or {})}
    umbra('open', base + '/y1')
    _fill(umbra, 'y1', v)
    umbra('click', 'button[type="submit"]')
    _done(umbra, 'saved')


def y2(umbra, base, v=None):
    v = {**DEFAULTS['y2'], **(v or {})}
    umbra('open', base + '/y2')
    _fill(umbra, 'y2', v)
    umbra('click', 'button[type="submit"]')
    umbra('wait', '--js', "document.getElementById('out').textContent.startsWith('created #')")


def y3(umbra, base, v=None):
    v = {**DEFAULTS['y3'], **(v or {})}
    umbra('open', base + '/y3')
    _fill(umbra, 'y3', v)
    umbra('click', '#save')
    umbra('wait', '--text', 'Saved')


def y4(umbra, base, v=None):
    v = {**DEFAULTS['y4'], **(v or {})}
    umbra('open', base + '/y4')
    _fill(umbra, 'y4', v)
    umbra('click', 'button[type="submit"]')
    _done(umbra, 'applied')


def y5(umbra, base, v=None):
    v = {**DEFAULTS['y5'], **(v or {})}
    umbra('open', base + '/y5')
    _fill(umbra, 'y5', v)
    umbra('click', '#hold button')
    _done(umbra, f"hold {v['seat']}")
    umbra('click', '#book button')
    _done(umbra, f"book {v['seat']}")


ERRANDS = {'y1': y1, 'y2': y2, 'y3': y3, 'y4': y4, 'y5': y5}
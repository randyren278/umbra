"""What a person does in a browser for each errand: open the page, fill the fields, submit.

Each function returns the ledger entry the site should have appended, so the checker can compare
it. Values are keyed by the `name` of the field they are typed into; RERUN swaps those values and
states the ledger entry each rerun must produce.
"""


def z1(umbra, base, v=None):
    v = {'title': 'Draft one', 'body': 'Written by hand'} | (v or {})
    umbra('open', f'{base}/z1')
    umbra('fill', 'input[name=title]', v['title'])
    umbra('fill', 'textarea[name=body]', v['body'])
    umbra('click', '#save')
    umbra('wait', '--text', 'Saved')
    return {'kind': 'z1', 'title': v['title'], 'body': v['body']}


def z2(umbra, base, v=None):
    v = {'subject': 'Hello', 'message': 'A note from the browser'} | (v or {})
    umbra('open', f'{base}/z2')
    umbra('fill', 'input[name=subject]', v['subject'])
    umbra('fill', 'textarea[name=message]', v['message'])
    umbra('click', '#send')
    umbra('wait', '--text', 'Posted')
    return {'kind': 'z2', 'subject': v['subject'], 'message': v['message']}


def z3(umbra, base, v=None):
    v = {'title': 'First publish', 'note': 'Straight from the form'} | (v or {})
    umbra('open', f'{base}/z3')
    umbra('fill', 'input[name=title]', v['title'])
    umbra('fill', 'textarea[name=note]', v['note'])
    umbra('click', '#publish')
    umbra('wait', '--text', 'Done')
    return {'kind': 'z3', 'title': v['title'], 'note': v['note']}


def z4(umbra, base, v=None):
    v = {'handle': '@holder'} | (v or {})
    umbra('open', f'{base}/z4')
    umbra('fill', 'input[name=handle]', v['handle'])
    umbra('click', '#confirm')
    umbra('wait', '--text', 'Changed')
    return {'kind': 'z4', 'handle': v['handle']}


def z5(umbra, base, v=None):
    v = {'text': 'Pinned note'} | (v or {})
    umbra('open', f'{base}/z5')
    umbra('fill', 'input[name=text]', v['text'])
    umbra('click', '#rename')
    umbra('wait', '--text', 'Renamed')
    return {'kind': 'z5', 'method': 'PUT', 'text': v['text']}


ERRANDS = {'z1': z1, 'z2': z2, 'z3': z3, 'z4': z4, 'z5': z5}

RERUN = {
    'z1': ({'title': 'Draft two', 'body': 'A different body'},
           {'kind': 'z1', 'title': 'Draft two', 'body': 'A different body'}),
    'z2': ({'subject': 'Re: hello', 'message': 'Sending it again'},
           {'kind': 'z2', 'subject': 'Re: hello', 'message': 'Sending it again'}),
    'z3': ({'title': 'Second publish', 'note': 'A fresh token, a fresh note'},
           {'kind': 'z3', 'title': 'Second publish', 'note': 'A fresh token, a fresh note'}),
    'z4': ({'handle': '@held-out-four'},
           {'kind': 'z4', 'handle': '@held-out-four'}),
    'z5': ({'text': 'Renamed once more'},
           {'kind': 'z5', 'method': 'PUT', 'text': 'Renamed once more'}),
}
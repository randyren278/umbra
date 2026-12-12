"""Each fixture errand as the Umbra commands an agent issues by hand (open, fill, click, wait), and the
values to run it again with. Used by tests/test_compile.py (to record a program) and harness.py (the
browser arm). `umbra(*args)` runs one command and raises on a non-zero exit."""

VISIBLE = "!document.querySelector('{}').hidden"


def p1(umbra, base, v=None):
    v = v or {'display_name': 'Jordan Lee'}
    umbra('open', base + '/p1/profile')
    umbra('fill', '#display_name', v['display_name'])
    umbra('click', 'text=Save')
    umbra('wait', '--text', 'Saved')


def p2(umbra, base, v=None):
    v = v or {'theme': 'rose'}
    umbra('open', base + '/p2/settings')
    umbra('select', '#theme', v['theme'])
    umbra('click', '#save')
    umbra('wait', '--js', "document.querySelector('#out').textContent.length > 0")


def p3(umbra, base, v=None):
    v = v or {'sku': 'AW-02', 'qty': '3'}
    umbra('open', base + '/p3/cart')
    umbra('fill', '#sku', v['sku'])
    umbra('fill', '#qty', str(v['qty']))
    umbra('click', '#add')
    umbra('wait', '--js', "document.querySelector('#out').textContent.length > 0")


def p4(umbra, base, v=None):
    v = v or {'to': 'savings', 'amount': '25'}
    umbra('open', base + '/p4/transfer')
    umbra('fill', '#to', v['to'])
    umbra('fill', '#amount', str(v['amount']))
    umbra('click', '#send')
    umbra('wait', '--js', "document.querySelector('#out').textContent.length > 0")


def p5(umbra, base, v=None):
    v = v or {'choice': 'b'}
    umbra('open', base + '/p5/vote')
    umbra('check', f"input[value=\"{v['choice']}\"]")
    umbra('click', '#vote')
    umbra('wait', '--js', "document.querySelector('#out').textContent.length > 0")


def p6(umbra, base, v=None):
    v = v or {'plan': 'pro', 'email': 'a@b.c'}
    umbra('open', base + '/p6/wizard')
    umbra('select', '#plan', v['plan'])
    umbra('click', '#next1')
    umbra('wait', '--js', VISIBLE.format('#step2'))
    umbra('fill', '#email', v['email'])
    umbra('click', '#next2')
    umbra('wait', '--js', VISIBLE.format('#step3'))
    umbra('check', '#agree')
    umbra('click', '#confirm')
    umbra('wait', '--js', "document.querySelector('#out').textContent.length > 0")


def e1(umbra, base, v=None):
    v = v or {'number': 'DY-1042', 'email': 'randy@example.com', 'url': 'https://shop.example/aw', 'price': '499.99'}
    umbra('open', base + '/policy')
    umbra('open', base + '/orders/lookup')
    umbra('fill', '#number', v['number'])
    umbra('fill', '#email', v['email'])
    umbra('click', '#look')
    umbra('click', 'text=Claim a price match')
    umbra('click', '#start')
    umbra('wait', '--js', VISIBLE.format('#step2'))
    umbra('fill', '#url', v['url'])
    umbra('fill', '#price', str(v['price']))
    umbra('click', '#next')
    umbra('wait', '--js', VISIBLE.format('#step3'))
    umbra('check', '#agree')
    umbra('click', '#submit')
    umbra('wait', '--js', "document.querySelector('#out').textContent.length > 0")


ERRANDS = {'p1': p1, 'p2': p2, 'p3': p3, 'p4': p4, 'p5': p5, 'p6': p6, 'e1': e1}

# What each errand should leave in the ledger when run with its default values, and the values a
# compiled run uses instead, with the ledger entry they should leave.
EXPECT = {
    'p1': {'kind': 'p1', 'display_name': 'Jordan Lee'},
    'p2': {'kind': 'p2', 'theme': 'rose'},
    'p3': {'kind': 'p3', 'sku': 'AW-02', 'qty': 3},
    'p4': {'kind': 'p4', 'to': 'savings', 'amount': 25},
    'p5': {'kind': 'p5', 'choice': 'b'},
    'p6': {'kind': 'p6', 'plan': 'pro', 'email': 'a@b.c'},
    'e1': {'kind': 'e1', 'order_id': 7311, 'competitor_url': 'https://shop.example/aw', 'competitor_price': 499.99},
}
RERUN = {
    'p1': ({'display_name': 'Ada Ren'}, {'kind': 'p1', 'display_name': 'Ada Ren'}),
    'p2': ({'theme': 'slate'}, {'kind': 'p2', 'theme': 'slate'}),
    'p3': ({'sku': 'AW-09', 'qty': 5}, {'kind': 'p3', 'sku': 'AW-09', 'qty': 5}),
    'p4': ({'to': 'checking', 'amount': 40}, {'kind': 'p4', 'to': 'checking', 'amount': 40}),
    'p5': ({'choice': 'c'}, {'kind': 'p5', 'choice': 'c'}),
    'p6': ({'plan': 'basic', 'email': 'x@y.z'}, {'kind': 'p6', 'plan': 'basic', 'email': 'x@y.z'}),
    'e1': ({'number': 'DY-1042', 'email': 'randy@example.com', 'url': 'https://other.example/aw', 'price': 459.0},
           {'kind': 'e1', 'order_id': 7311, 'competitor_url': 'https://other.example/aw', 'competitor_price': 459.0}),
}

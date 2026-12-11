"""Learned forms: `learn-forms` saves a page's forms as actions of a site, `act` fills one with native
input (a preview) or submits it, and `umbra mcp` marks act as destructive.

    python3 tests/test_forms.py [-v] [FormsTests.test_name ...]
"""
import json
import re
import subprocess
import unittest
import urllib.parse

import test_umbra as base
from server import Server

PROFILE = """<!doctype html><title>Settings</title>
<h1>Settings</h1>
<h2>Profile</h2>
<form id="FORM_ID" method="post" action="/profile/save">
  <input type="hidden" name="csrf" value="csrf-secret-123">
  <label>Full name <input name="name" value="Alex Doe" required maxlength="40"></label>
  <label>Plan <select name="plan"><option value="free">Free</option><option value="pro">Pro</option></select></label>
  <label><input type="checkbox" name="notify"> Email me</label>
  <fieldset><legend>Contact by</legend>
    <label><input type="radio" name="contact" value="email" checked> Email</label>
    <label><input type="radio" name="contact" value="phone"> Phone</label>
  </fieldset>
  <label>Bio <textarea name="bio"></textarea></label>
  <button>Save profile</button>
</form>
<h2>Sign in</h2>
<form method="post" action="/login"><input name="user"><input type="password" name="pass"><button>Sign in</button></form>
<h2>Verify</h2>
<form method="post" action="/verify"><input name="code" autocomplete="one-time-code"><button>Verify</button></form>
<form method="post" action="/logout"><label><input type="checkbox" name="everywhere"> All devices</label><button>Log out</button></form>
<h2>Display name</h2>
<form id="react-form"><input id="display" aria-label="Display name"><button>Save name</button><p role="status" id="out"></p></form>
<script>
// Like a React controlled input: the state is the truth, and only input events change it.
let state = 'Pat';
const d = document.getElementById('display');
d.value = state;
d.addEventListener('input', e => { state = e.target.value; d.value = state; });
document.getElementById('react-form').addEventListener('submit', async e => {
  e.preventDefault();
  await fetch('/react/save', {method: 'POST', body: JSON.stringify({display: state})});
  document.getElementById('out').textContent = 'Saved ' + state;
});
</script>"""

REFUND = """<!doctype html><title>Refund</title><h1>Refund order {order}</h1>
<form method="post"><label>Amount <input name="amount" type="number" required></label>
<label>Reason <select name="reason"><option value="">Choose</option><option value="damaged">Damaged</option><option value="late">Late</option></select></label>
<button>Request refund</button></form>"""

PROPERTY = re.compile(r'^[a-zA-Z0-9_.-]{1,64}$')
VALUES = {'name': 'Jordan Lee', 'plan': 'Pro', 'notify': True, 'contact': 'phone', 'bio': 'Hi there'}


def form(body):
    return {k: v for k, v in urllib.parse.parse_qs(body.decode(), keep_blank_values=True).items()}


class FormsTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        cls.form_id = 'profile-form'

        @srv.route('/settings')
        def settings(h):
            h.reply(200, PROFILE.replace('FORM_ID', cls.form_id) if cls.form_id else '<title>Settings</title><p>Moved</p>')

        srv.route('/profile/save')(lambda h: h.reply(200, '<title>Saved</title><p class="flash">Profile saved</p>'))
        srv.route('/react/save')(lambda h: h.reply(200, '{"ok":true}', 'application/json'))
        for order in ('1017', '2048'):
            srv.route(f'/orders/{order}/refund')(lambda h, order=order: h.reply(
                200, REFUND.replace('{order}', order) if h.command == 'GET' else '<title>Refund requested</title><p role="alert">Refund requested</p>'))
        srv.page('/plain', '<title>plain</title><p>No forms here</p>')
        srv.page('/address', '<title>Address</title><h2>Shipping address</h2><form method="post" action="/address/save">'
                             '<input name="street" aria-label="Street"><input name="state" aria-label="State">'
                             '<input name="code" aria-label="Postal code"><button>Save address</button></form>')
        srv.route('/address/save')(lambda h: h.reply(200, '<title>Address saved</title>'))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        type(self).form_id = 'profile-form'
        self.srv.log.clear()
        self.assertExit(self.umbra('open', self.srv.url('/settings'), '--tab', 'work'), 0)

    def tearDown(self):
        self.umbra('stop')

    def json(self, *args, code=0):
        r = self.umbra(*args, '--json')
        self.assertExit(r, code)
        return json.loads(r.out or r.err)

    def learn(self, tab='work'):
        return {a['name']: a for a in self.json('learn-forms', 'shop', '--tab', tab)['actions']}

    def act(self, action, values, *flags, code=0):
        return self.json('act', 'shop', action, '--values', json.dumps(values), *flags, code=code)

    def posts(self, path):
        return [r for r in self.srv.requests(path) if r.method == 'POST']

    def test_learns_each_form_shape_and_never_a_value(self):
        learned = self.learn()
        self.assertEqual(set(learned), {'profile', 'display_name'}, 'no password, one-time-code or log-out form')
        profile = learned['profile']
        self.assertEqual(profile['url'], self.srv.url('/settings'))
        self.assertEqual(profile['method'], 'POST')
        self.assertEqual(profile['submit'], 'Save profile')
        fields = {f['name']: f for f in profile['fields']}
        self.assertEqual(list(fields), ['name', 'plan', 'notify', 'contact', 'bio'], 'the hidden csrf is the page\'s, not a field')
        self.assertEqual(fields['name'], {'name': 'name', 'label': 'Full name', 'type': 'text', 'required': True, 'maxlength': 40})
        self.assertEqual(fields['plan']['options'], [{'value': 'free', 'label': 'Free'}, {'value': 'pro', 'label': 'Pro'}])
        self.assertEqual(fields['notify']['type'], 'checkbox')
        self.assertEqual(fields['contact']['label'], 'Contact by')
        self.assertEqual(fields['contact']['options'], [{'value': 'email', 'label': 'Email'}, {'value': 'phone', 'label': 'Phone'}])
        self.assertEqual(fields['bio']['type'], 'textarea')
        self.assertEqual(learned['display_name']['fields'][0]['name'], 'display')
        saved = base.LOCKS / f'forms-{self.profile}.json'
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        for leak in ('Alex Doe', 'csrf', 'Pat', 'pass', 'everywhere'):
            self.assertNotIn(leak, saved.read_text())
        self.assertEqual(set(self.learn()), set(learned), 'learning again updates, never duplicates')
        self.assertEqual(len(json.loads(saved.read_text())['shop']), 2)
        listed = self.umbra('forms')
        self.assertExit(listed, 0)
        self.assertIn(f'shop profile  POST {self.srv.url("/settings")}  name* plan notify contact bio', listed.text)

    def test_a_page_without_forms_learns_nothing_and_is_not_an_error(self):
        self.assertExit(self.umbra('open', self.srv.url('/plain'), '--tab', 'plain'), 0)
        self.assertEqual(self.json('learn-forms', 'shop', '--tab', 'plain')['actions'], [])
        self.assertExit(self.umbra('forms', 'shop'), 64)
        self.assertExit(self.umbra('learn-forms', 'Shop_1', '--tab', 'plain'), 64)

    def test_preview_fills_and_reads_back_without_submitting(self):
        self.learn()
        preview = self.act('profile', VALUES)
        self.assertFalse(preview['submitted'])
        self.assertEqual(preview['values'], {'name': 'Jordan Lee', 'plan': 'pro', 'notify': True, 'contact': 'phone', 'bio': 'Hi there'})
        self.assertEqual(preview['submit'], 'Save profile')
        self.assertEqual(preview['found'], 'id')
        self.assertEqual(self.posts('/profile/save'), [], 'a preview never submits')
        empty = self.act('profile', {'name': ''})
        self.assertIn('name', empty['invalid'], 'a required field left empty is reported')
        refused = self.umbra('act', 'shop', 'profile', '--values', '{"name": ""}', '--submit')
        self.assertExit(refused, 4)
        self.assertSays(refused, 'name')
        self.assertEqual(self.posts('/profile/save'), [])

    def test_submit_posts_exactly_the_values_and_the_page_csrf(self):
        self.learn()
        done = self.act('profile', VALUES, '--submit')
        self.assertTrue(done['submitted'])
        self.assertTrue(done['navigated'])
        self.assertEqual(done['title'], 'Saved')
        self.assertIn('Profile saved', done['messages'])
        [post] = self.posts('/profile/save')
        self.assertEqual(form(post.body), {'csrf': ['csrf-secret-123'], 'name': ['Jordan Lee'], 'plan': ['pro'], 'notify': ['on'],
                                           'contact': ['phone'], 'bio': ['Hi there']})

    def test_a_controlled_input_gets_native_input(self):
        self.learn()
        done = self.act('display_name', {'display': 'Jordan'}, '--submit')
        [post] = self.posts('/react/save')
        self.assertEqual(json.loads(post.body), {'display': 'Jordan'}, 'the page\'s own state saw the typing')
        self.assertIn('Saved Jordan', done['messages'])

    def test_params_fill_the_page_url(self):
        self.assertExit(self.umbra('open', self.srv.url('/orders/1017/refund'), '--tab', 'order'), 0)
        refund = self.learn('order')['refund_order']
        self.assertEqual(refund['url'], self.srv.url('/orders/{order_id}/refund'))
        self.assertEqual(refund['params'], ['order_id'])
        missing = self.umbra('act', 'shop', 'refund_order', '--values', '{"amount": 5}')
        self.assertExit(missing, 64)
        self.assertSays(missing, 'order_id', '1017')
        done = self.json('act', 'shop', 'refund_order', '--params', '{"order_id": 2048}', '--values', '{"amount": 12, "reason": "Damaged"}', '--submit')
        self.assertEqual(done['title'], 'Refund requested')
        self.assertEqual(self.posts('/orders/1017/refund'), [])
        [post] = self.posts('/orders/2048/refund')
        self.assertEqual(form(post.body), {'amount': ['12'], 'reason': ['damaged']})

    def test_a_renamed_form_is_found_by_its_fields_and_a_gone_one_says_learn_again(self):
        self.learn()
        type(self).form_id = 'profile-v2'
        self.assertEqual(self.act('profile', {'name': 'Jordan Lee'})['found'], 'fields')
        type(self).form_id = ''
        gone = self.umbra('act', 'shop', 'profile', '--values', '{"name": "Jordan Lee"}')
        self.assertExit(gone, 4)
        self.assertSays(gone, 'learn-forms shop')

    def test_refuses_unknown_fields_credentials_and_bad_options(self):
        self.learn()
        unknown = self.umbra('act', 'shop', 'profile', '--values', '{"nickname": "J"}')
        self.assertExit(unknown, 64)
        self.assertSays(unknown, 'nickname', 'bio')
        for name in ('password', 'session_token', 'otp'):
            refused = self.umbra('act', 'shop', 'profile', '--values', json.dumps({name: 'x'}))
            self.assertExit(refused, 64)
            self.assertSays(refused, name, 'credential')
        self.assertExit(self.umbra('act', 'shop', 'profile', '--values', '{"contact": "fax"}'), 64)
        self.assertExit(self.umbra('act', 'shop', 'profile', '--values', '[1]'), 64)
        self.assertExit(self.umbra('act', 'shop', 'nope'), 64)
        self.assertEqual(self.posts('/profile/save'), [])

    def test_ordinary_fields_named_like_query_secrets_still_fill(self):
        self.assertExit(self.umbra('open', self.srv.url('/address'), '--tab', 'work'), 0)
        self.json('learn-forms', 'shop', '--tab', 'work')
        self.act('shipping_address', {'street': '1 Main St', 'state': 'BC', 'code': 'V6T 1Z4'}, '--submit')
        [post] = self.posts('/address/save')
        self.assertEqual(form(post.body), {'street': ['1 Main St'], 'state': ['BC'], 'code': ['V6T 1Z4']})
        refused = self.umbra('act', 'shop', 'shipping_address', '--values', '{"password_hint": "x"}')
        self.assertExit(refused, 64)
        self.assertSays(refused, 'password_hint', 'credential')

    def test_forget(self):
        self.learn()
        self.assertExit(self.umbra('forms', 'shop', '--forget'), 0)
        self.assertIn('no forms learned', self.umbra('forms').text)
        self.assertExit(self.umbra('act', 'shop', 'profile'), 64)

    def test_mcp_marks_act_destructive(self):
        mcp = base.spawn('mcp', profile=self.profile, stdin=subprocess.PIPE)
        try:
            def request(id, method, params):
                mcp.stdin.write((json.dumps({'jsonrpc': '2.0', 'id': id, 'method': method, 'params': params}) + '\n').encode())
                mcp.stdin.flush()
                return json.loads(mcp.stdout.readline())['result']
            request(1, 'initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}})
            tools = {t['name']: t for t in request(2, 'tools/list', {})['tools']}
            self.assertTrue(tools['act']['annotations']['destructiveHint'])
            self.assertFalse(tools['act']['annotations']['readOnlyHint'])
            self.assertFalse(tools['learn-forms']['annotations']['destructiveHint'])
            for name in ('act', 'learn-forms', 'forms'):
                self.assertTrue(all(PROPERTY.match(key) for key in tools[name]['inputSchema']['properties']), name)
        finally:
            mcp.stdin.close()
            mcp.wait(10)


if __name__ == '__main__':
    unittest.main()

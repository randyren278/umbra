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
<h2>Confirm sign-in</h2>
<form method="post" action="/confirm"><input name="otpCode" aria-label="Code from your app"><button>Confirm</button></form>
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

REPO = """<!doctype html><title>Repo</title>RENAME<h2>Danger zone</h2>
<form id=delete-form method=post action=/repo/delete><label>Type the name to confirm <input name=name></label><button>Delete repository</button></form>"""
RENAME = '<h2>Rename</h2><form id=rename-form method=post action=/repo/rename><label>Name <input name=name></label>{}<button>Rename</button></form>'

CART = '<!doctype html><title>Cart</title><h2>Cart</h2>' + ''.join(
    f'<form id=row-{i} method=post action=/cart/qty><label>Qty {i} <input name=qty value=1></label>'
    f'<input type=hidden name=item value={i}><button>Update</button></form>' for i in (1, 2, 3))

# Typing removes the error line, which shifts every later element's position among its siblings.
ITEM = """<!doctype html><title>Edit</title><h2>Edit item</h2>
<form id=f method=post action=/item/save><p class=error id=err>Title is required</p><input name=title aria-label=Title><input name=body aria-label=Body>
<button>Save</button><button type=button onclick="fetch('/item/delete',{method:'POST'})">Delete</button></form>
<script>document.querySelector('[name=title]').addEventListener('input', () => document.getElementById('err')?.remove())</script>"""

BOOKING = """<label>Time <select name=time>
  <option value=17>5 pm</option><option value=18>6 pm</option><option value=19>7 pm</option>
</select></label>
<label>Party <select name=party onchange="if (this.value === '4') this.form.elements.time.value = '18'">
  <option>2</option><option>4</option>
</select></label>"""

DRAFT = '<!doctype html><title>Post</title><h2>Draft</h2><form id=d method=post action=/post/save><label>Text <input name=text></label>BUTTONS</form>'

PREFS = """<!doctype html><title>Prefs</title><h2>Preferences</h2>
<form method=post action=/prefs/save><label>Sort <select name=sort onchange="this.form.submit()"><option value=a>A</option><option value=b>B</option></select></label>
<label>Note <input name=note oninput="history.replaceState(null, '', '/prefs?typed=1')"></label><button>Save</button></form>"""

BIO = """<!doctype html><title>Bio</title><h2>About you</h2>
<form method=post action=/bio/save><label style="display:contents">Bio <textarea name=bio>My private medical history note</textarea></label>
<label>Card <select name=card><option value=tok_4242>Visa ending 4242</option></select></label><button>Save</button></form>"""

# Typing adds an element named querySelectorAll, which shadows document.querySelectorAll for every script:
# the read-back after filling throws.
CLOBBER = """<!doctype html><title>Nick</title><h2>Nickname</h2>
<form method=post action=/nick/save><label>Nick <input name=nick oninput="document.body.insertAdjacentHTML('beforeend', '<img name=querySelectorAll>')"></label><button>Save</button></form>"""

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
        cls.rename, cls.buttons = RENAME.format(''), '<button name=op value=save>Save draft</button>'
        srv.route('/repo')(lambda h: h.reply(200, REPO.replace('RENAME', cls.rename)))
        srv.route('/post')(lambda h: h.reply(200, DRAFT.replace('BUTTONS', cls.buttons)))
        for path, page in (('/cart', CART), ('/item', ITEM), ('/prefs', PREFS), ('/bio', BIO), ('/nick', CLOBBER)):
            srv.page(path, page)
        for path in ('/repo/rename', '/repo/delete', '/cart/qty', '/item/save', '/item/delete', '/post/save', '/prefs/save', '/bio/save'):
            srv.page(path, '<title>Done</title>')

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        type(self).form_id = 'profile-form'
        type(self).rename, type(self).buttons = RENAME.format(''), '<button name=op value=save>Save draft</button>'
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

    def test_a_script_submit_that_times_out_after_enter_keeps_the_other_page_out(self):
        from threading import Event

        release = Event()

        @self.srv.route('/hold-note')
        def hold(h):
            release.wait(9)
            h.reply(body='go')

        self.srv.page('/note', '''<title>Note</title><form aria-label="Quick note" action="/note/save" method=post>
<input name=note aria-label=Note></form>
<script>
document.querySelector('input').onkeydown = event => {
  if (event.key !== 'Enter') return;
  const hold = new XMLHttpRequest();
  hold.open('GET', '/hold-note', false);
  hold.send();
};
</script>''')
        self.assertExit(self.umbra('open', self.srv.url('/note'), '--tab', 'note'), 0)
        name = next(iter(self.learn('note')))
        self.assertExit(self.umbra('tab', 'select', 'work'), 0)
        try:
            error = self.json('script', "await umbra.read(%s); await umbra.act('shop', %s, {values: {note: 'milk'}, submit: true, timeout: 4})"
                              % (json.dumps(self.srv.url('/plain')), json.dumps(name)), code=2)['error']
            self.assertEqual(len(self.srv.requests('/hold-note')), 1)
        finally:
            release.set()
        self.assertIn('may have taken effect', error['hint'])
        self.assertIn('act: ', error['message'])
        self.assertNotIn('page:', error['message'])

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

    def test_forms_learned_before_action_paths_were_kept_still_act(self):
        self.learn()
        saved = base.LOCKS / f'forms-{self.profile}.json'
        forms = json.loads(saved.read_text())
        for action in forms['shop'].values():
            del action['action']
        saved.write_text(json.dumps(forms))
        self.assertEqual(self.act('profile', {'name': 'Jordan Lee'})['values']['name'], 'Jordan Lee')

    def test_forget(self):
        self.learn()
        self.assertExit(self.umbra('forms', 'shop', '--forget'), 0)
        self.assertIn('no forms learned', self.umbra('forms').text)
        self.assertExit(self.umbra('act', 'shop', 'profile'), 64)

    def visit(self, path):
        self.assertExit(self.umbra('open', self.srv.url(path), '--tab', 'work'), 0)
        return self.learn()

    def test_forms_with_the_same_fields_stay_apart(self):
        learned = self.visit('/repo')
        self.assertEqual(set(learned), {'rename', 'danger_zone'})
        self.assertEqual(learned['rename']['submit'], 'Rename')
        self.assertEqual(learned['danger_zone']['submit'], 'Delete repository')
        self.assertEqual(set(self.learn()), {'rename', 'danger_zone'}, 'learning again finds each one again')
        self.act('rename', {'name': 'repo2'}, '--submit')
        [post] = self.posts('/repo/rename')
        self.assertEqual(form(post.body), {'name': ['repo2']})
        self.assertEqual(self.posts('/repo/delete'), [])

    def test_a_gone_form_never_falls_back_to_one_that_submits_elsewhere(self):
        type(self).rename = RENAME.format('<label>Description <input name=description></label>')
        self.visit('/repo')
        type(self).rename = ''
        gone = self.umbra('act', 'shop', 'rename', '--values', '{"name": "repo2"}', '--submit')
        self.assertExit(gone, 4)
        self.assertSays(gone, 'learn-forms shop')
        self.assertEqual(self.posts('/repo/delete'), [])

    def test_per_row_forms_learn_as_one_action_that_act_calls_ambiguous(self):
        learned = self.visit('/cart')
        self.assertEqual(list(learned), ['cart'])
        refused = self.umbra('act', 'shop', 'cart', '--values', '{"qty": 7}', '--submit')
        self.assertExit(refused, 4)
        self.assertSays(refused, 'ambiguous')
        self.assertEqual(self.posts('/cart/qty'), [])

    def test_a_page_that_shifts_while_typing_still_gets_the_learned_button(self):
        self.visit('/item')
        done = self.act('edit_item', {'title': 'T2', 'body': 'B'}, '--submit')
        self.assertEqual(done['submit'], 'Save')
        [post] = self.posts('/item/save')
        self.assertEqual(form(post.body), {'title': ['T2'], 'body': ['B']})
        self.assertEqual(self.posts('/item/delete'), [])

    def test_a_changed_menu_cannot_send_an_order_to_another_counter(self):
        for event, status in [('focus', 2), ('input', 2), ('change', 2), ('none', 0)]:
            with self.subTest(event=event):
                receipt = f'/reserved/{event}'
                self.srv.page(receipt, '<title>Reserved</title>')
                self.srv.page('/pickup', f"""<form method=post aria-label=Order action={receipt}>
<label>Counter<select name=counter>
  <option value=e>East</option><option value=w>West</option><option value=n>North</option>
</select></label><button>Order</button></form>
<script>
const f = document.querySelector('select');
f.onfocus = f.oninput = f.onchange = e => {{
    if (e.type === '{event}') f.options[1].value = 'n';
}};
</script>""")
                self.json('open', self.srv.url('/pickup'), '--tab', 'order')
                result = self.umbra('act', 'here', 'order', '--values', '{"counter":"w"}', '--submit', '--tab', 'order')
                self.assertExit(result, status)
                if status:
                    self.assertEqual(self.posts(receipt), [])
                    self.assertSays(result, 'snapshot')
                else:
                    [post] = self.posts(receipt)
                    self.assertEqual(form(post.body), {'counter': ['w']})

    def booking(self, fields, button='<button>Book</button>'):
        self.srv.page('/book', f'<form aria-label=Book method=post action=/book/save>{fields}{button}</form>')
        self.srv.page('/book/save', '<title>Booked</title>')
        self.json('open', self.srv.url('/book'), '--tab', 'work')

    def assertBookingRefused(self, values, field, choice='', site='here', blocked=False):
        refused = self.json('act', site, 'book', '--values', json.dumps(values), '--submit', code=4)
        message = f'The page changed {field} after it was set{choice}, so Umbra did not submit the form. Check the page before retrying.'
        error = {'code': 4, 'message': message}
        if blocked:
            url = self.srv.url('/book/save')
            error.update(blocked=[url], hint=f'the page tried to send the form when a field changed; Umbra stopped it: {url}')
        self.assertEqual(refused, {'error': error})
        self.assertEqual(self.posts('/book/save'), [])

    def test_submit_rechecks_the_menu_here_and_when_saved(self):
        self.booking(BOOKING)
        self.learn()
        values = {'time': '7 pm', 'party': '4'}
        for site in ('here', 'shop'):
            with self.subTest(site=site):
                self.assertBookingRefused(values, 'time', ' to "7 pm"', site)
        preview = self.json('act', 'here', 'book', '--values', json.dumps(values))
        self.assertFalse(preview['submitted'])
        self.assertEqual(preview['values'], {'time': '18', 'party': '4'})
        self.assertEqual(self.posts('/book/save'), [])

    def test_submit_rechecks_each_selected_option(self):
        for change in ("value = '18'", 'selected = false', 'disabled = true'):
            with self.subTest(change=change):
                self.booking(f"""<select name=time multiple><option value=17>5 pm</option><option value=19>7 pm</option></select>
<select name=party onchange="this.form.elements.time.options[1].{change}"><option>2</option><option>4</option></select>""")
                self.assertBookingRefused({'time': ['17', '19'], 'party': '4'}, 'time', ' to "5 pm", "7 pm"')

    def test_submit_rechecks_checked_states(self):
        for controls, value, change in (
                ('<input type=checkbox name=seat>', True, 'seat.checked = false'),
                ('<input type=checkbox name=seat>', False, 'seat.checked = true'),
                ('<input type=radio name=seat value=a><input type=radio name=seat value=b>', 'b', 'seat[0].checked = true'),
                ('<input type=checkbox name=seat value=a><input type=checkbox name=seat value=b>', ['a'], 'seat[0].checked = false')):
            with self.subTest(change=change):
                self.booking(controls + f'<input name=guest oninput="this.form.elements.{change}">')
                self.assertBookingRefused({'seat': value, 'guest': 'Guest'}, 'seat')

    def test_submit_rechecks_text_without_echoing_it(self):
        for change in ("value = ''", "value = 'another draft'", "value = 'PRIVATE-NOTE'", 'remove()', "outerHTML = '<input name=note value=other>'"):
            with self.subTest(change=change):
                self.booking(f"""<input name=note value="saved draft">
<select name=party onchange="this.form.elements.note.{change}"><option>2</option><option>4</option></select>""")
                self.assertBookingRefused({'note': 'private note', 'party': '4'}, 'note')
        # Restoring the original input still changes what the first field accepted on blur.
        for kind, value, formatted in (('text', '25', '025.00'), ('tel', '5551234', '+1 5551234')):
            with self.subTest(kind=kind):
                self.booking(f"""<input name=note type={kind} onblur="this.value = '{formatted}'">
<input name=guest onblur="this.form.elements.note.value = '{value}'">""")
                self.assertBookingRefused({'note': value, 'guest': 'Guest'}, 'note')

    def test_submit_rechecks_after_blur_hover_or_focus(self):
        for send in ('', '; this.form.submit()'):
            with self.subTest(enter=True, send=send):
                self.booking(f"""<select name=t><option value=6>6 pm</option><option value=7>7 pm</option></select>
<input name=guest onchange="this.form.elements.t.value = 6{send}">""", '')
                self.assertBookingRefused({'t': '7', 'guest': 'Al'}, 't', ' to "7 pm"', blocked=bool(send))
        for button, focus in (("""<button onmouseover="this.form.elements.note.value = ''">Book</button>""", ''),
                              ('', 'onfocus="this.value = this.defaultValue"')):
            with self.subTest(button=button):
                self.booking(f'<input name=note {focus}><select name=party><option>2</option><option>4</option></select>', button)
                self.assertBookingRefused({'note': 'private note', 'party': '4'}, 'note')
        with self.subTest(hover='replaced button'):
            self.booking('<input name=note>', """<button onmouseover="this.outerHTML = '<button>Book</button>'">Book</button>""")
            refused = self.json('act', 'here', 'book', '--values', '{"note":"private note"}', '--submit', code=2)
            self.assertRegex(refused['error']['message'], r'^could not confirm button "Book" \(e\d+\) under the pointer \(no click sent\)\. Take a new snapshot before retrying\.$')
            self.assertEqual(self.posts('/book/save'), [])

    def test_submit_keeps_accepted_values(self):
        for fields, values, expected in (
                (BOOKING, {'time': '7 pm', 'party': '2'}, {'time': ['19'], 'party': ['2']}),
                (BOOKING, {'party': '4'}, {'time': ['18'], 'party': ['4']}),
                ("""<input name=note onblur="this.value = ''">""", {'note': 'private note'}, {'note': ['']}),
                ("""<input name=qty type=number onblur="this.value = Number(this.value).toFixed(2)">
<input name=price onblur="this.value = '$' + Number(this.value).toFixed(2)">
<input name=date onblur="this.value = '6/1/2026'"><input name=site onblur="this.value = 'https://' + this.value">
<input name=city onblur="this.value = 'Vancouver, BC'"><input name=card onblur="this.value = '****' + this.value.slice(-4)">
<input name=tag onblur="this.form.elements.chip.value = this.value; this.value = ''"><input type=hidden name=chip>""",
                 {'qty': '25', 'price': '25.5', 'date': '2026-06-01', 'site': 'example.com', 'city': 'Van', 'card': '12345678', 'tag': 'Blue'},
                 {'qty': ['25.00'], 'price': ['$25.50'], 'date': ['6/1/2026'], 'site': ['https://example.com'],
                  'city': ['Vancouver, BC'], 'card': ['****5678'], 'tag': [''], 'chip': ['Blue']}),
                ("""<select name=rate multiple><option value=a>Standard</option><option value=b>Express $9</option></select>
<input name=guest onchange="this.form.elements.rate.options[1].label = 'Express $18'">""",
                 {'rate': ['a', 'b'], 'guest': 'Al'}, {'rate': ['a', 'b'], 'guest': ['Al']}),
                ("""<input name=note><input name=guest onchange="const n = this.form.elements.note; n.after(n.cloneNode()); n.name = 'old'">""",
                 {'note': 'Hi', 'guest': 'Al'}, {'old': ['Hi'], 'note': ['Hi'], 'guest': ['Al']}),
                ("""<input name=elements><input name=guest onchange="const n = this.previousElementSibling; n.replaceWith(n.cloneNode())">""",
                 {'elements': 'Hi', 'guest': 'Al'}, {'elements': ['Hi'], 'guest': ['Al']}),
                ("""<input type=checkbox name=seat value=a><input type=checkbox name=seat value=b>
<input type=checkbox name=seat value=all onchange="for (const box of this.form.elements.seat) box.checked = this.checked">""",
                 {'seat': ['all']}, {'seat': ['a', 'b', 'all']}),
                ("""<input name=phone type=tel onblur="this.value = this.value.slice(0,3) + '-' + this.value.slice(3)">
<input name=guest>""", {'phone': '5551234', 'guest': 'Guest'}, {'phone': ['555-1234'], 'guest': ['Guest']}),
                ("""<input name=guest oninput="this.value = this.value.replace(/[0-9]/g, '')" onblur="this.value = this.value.toLowerCase()">
<input name=note>""", {'guest': 'Sam7', 'note': 'Hi'}, {'guest': ['sam'], 'note': ['Hi']}),
                ("""<select name=time><option>5 pm</option><option>7 pm</option></select>
<select name=party onchange="this.form.elements.time.remove(0)"><option>2</option><option>4</option></select>""",
                 {'time': '7 pm', 'party': '4'}, {'time': ['7 pm'], 'party': ['4']}),
                ('''<input name=amount onblur="this.value = '$' + Number(this.value).toFixed(2)"><input name=day onblur="this.value = '06/01/2026'">
<input name=phone type=tel onblur="this.value = '+1 ' + this.value"><input name=note>''',
                 {'amount': '1000', 'day': '6/1/2026', 'phone': '5550123456', 'note': 'Hi'},
                 {'amount': ['$1000.00'], 'day': ['06/01/2026'], 'phone': ['+1 5550123456'], 'note': ['Hi']}),
                ('''<select name=time><option>5 pm</option><option>7 pm</option></select><input type=radio name=seat value=a><input type=radio name=seat value=b>
<input name=guest><select name=party onchange="rebuild(this.form)"><option>2</option><option>4</option></select><script>
function rebuild(f) { for (const el of [...f.elements]) if (el.name !== 'party' && el.name) {
  const copy = el.cloneNode(true); if (el.localName === 'select') copy.value = el.value; el.replaceWith(copy); } }</script>''',
                 {'time': '7 pm', 'seat': 'b', 'guest': 'Guest', 'party': '4'}, {'time': ['7 pm'], 'seat': ['b'], 'guest': ['Guest'], 'party': ['4']})):
            with self.subTest(fields=fields):
                self.booking(fields)
                done = self.json('act', 'here', 'book', '--values', json.dumps(values), '--submit')
                done.pop('request', None)
                self.assertEqual(done, {'site': 'here', 'action': 'book', 'found': 'fields', 'submit': 'Book', 'submitted': True,
                                        'navigated': True, 'changed': [], 'messages': [], 'title': 'Booked', 'url': self.srv.url('/book/save')})
                [post] = self.posts('/book/save')
                self.assertEqual(form(post.body), expected)
                self.srv.log.clear()

    def test_submit_presses_only_the_learned_button(self):
        self.visit('/post')
        type(self).buttons = '<button name=op value=delete>Delete draft</button><button name=op value=save>Save draft</button>'
        self.act('draft', {'text': 'hi'}, '--submit')
        [post] = self.posts('/post/save')
        self.assertEqual(form(post.body), {'text': ['hi'], 'op': ['save']})
        type(self).buttons = '<button name=op value=delete>Delete draft</button>'
        changed = self.umbra('act', 'shop', 'draft', '--values', '{"text": "hi"}', '--submit')
        self.assertExit(changed, 4)
        self.assertSays(changed, 'Save draft')
        self.assertEqual(len(self.posts('/post/save')), 1)

    def test_enter_only_submits_a_form_that_still_has_no_button(self):
        type(self).buttons = ''
        self.visit('/post')
        self.act('draft', {'text': 'hi'}, '--submit')
        [post] = self.posts('/post/save')
        self.assertEqual(form(post.body), {'text': ['hi']})
        type(self).buttons = '<button name=op value=delete>Delete draft</button>'
        refused = self.umbra('act', 'shop', 'draft', '--values', '{"text": "hi"}', '--submit')
        self.assertExit(refused, 4)
        self.assertSays(refused, 'button')
        self.assertEqual(len(self.posts('/post/save')), 1)

    def test_a_preview_stops_a_page_that_submits_when_a_field_changes(self):
        self.visit('/prefs')
        preview = self.act('preferences', {'sort': 'b', 'note': 'n'})
        self.assertFalse(preview['submitted'])
        self.assertEqual(self.posts('/prefs/save'), [], 'the page\'s own submit() was stopped')
        self.assertEqual(preview['blocked'], [self.srv.url('/prefs/save')])
        said = self.umbra('act', 'shop', 'preferences', '--values', '{"sort": "b"}')
        self.assertExit(said, 0)
        self.assertIn('stopped', said.text)
        self.assertEqual(preview['moved'], self.srv.url('/prefs?typed=1'), 'a same-page address change is reported')
        self.assertEqual(preview['values'], {'sort': 'b', 'note': 'n'})
        done = self.act('preferences', {'sort': 'b', 'note': 'n'}, '--submit')
        self.assertTrue(done['submitted'])
        [post] = self.posts('/prefs/save')
        self.assertEqual(form(post.body), {'sort': ['b'], 'note': ['n']}, 'only the learned button sent it, once, whole')

    def test_a_preview_whose_read_back_fails_is_an_error_not_an_empty_form(self):
        self.visit('/nick')
        r = self.umbra('act', 'shop', 'nickname', '--values', '{"nick": "Sam"}')
        self.assertExit(r, 2)
        self.assertIn('could not read the form back', r.err)
        self.assertEqual(self.posts('/nick/save'), [])

    def test_forms_file_keeps_no_page_data(self):
        self.assertExit(self.umbra('open', self.srv.url('/bio?email=alex%40example.com&q=diagnosis'), '--tab', 'work'), 0)
        about = self.learn()['about_you']
        self.assertEqual(about['url'], self.srv.url('/bio'))
        self.assertEqual({f['name']: f['label'] for f in about['fields']}, {'bio': 'Bio', 'card': 'Card'})
        text = (base.LOCKS / f'forms-{self.profile}.json').read_text()
        for leak in ('alex', 'diagnosis', 'medical'):
            self.assertNotIn(leak, text)
        self.assertIn('Visa ending 4242', text, 'option labels are part of the shape')
        self.assertExit(self.umbra('act', 'shop', 'about_you', '--values', '{"bio": "x"}'), 0)
        self.assertEqual(self.srv.requests('/bio')[-1].query, {})

    def test_refuses_every_credential_word(self):
        self.learn()
        for name in ('pin', 'user_pin', 'passcode', 'pass', 'mfa', 'totp_code', 'auth', 'sid', 'ticket', 'sig', 'session',
                     'csrf_x', 'api_key', 'nonce', 'userPin'):
            refused = self.umbra('act', 'shop', 'profile', '--values', json.dumps({name: 'x'}))
            self.assertExit(refused, 64)
            self.assertSays(refused, name, 'credential')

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

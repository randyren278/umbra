"""The compiler on real websites: practice sites built for automated testing, where test writes are
welcome. Every errand runs in one throwaway profile that is deleted afterwards (bench/compile/lane.py);
the owner's profile is never touched. Each errand is recorded once through ordinary Umbra commands,
compiled, dry-run, then committed RUNS times with new values, and each committed run is checked on the
site itself (its page or its API), never by trusting the run's own answer. Outcomes:

  scored        every committed run exited 0 and the site shows each one's effect
  refused       compile stop declined it, saying why (safe)
  safe failure  a run exited non-zero (the site, or a guard, said no)
  silent wrong  a run exited 0 and the site does not show its effect: the outcome that must never happen
  check failed  the check could not read the site, so there is no verdict

The last committed run of each errand follows a daemon restart (the sites file keeps their sessions),
as when an idle daemon has exited between two runs.

    python3 bench/compile/real.py [ERRAND ...] [--out docs/evaluation/compile/real.json]

Needs the network. Sites change and go down: a failure to set up an errand is reported as `setup
failed`, not as the compiler's. The account data these errands make is test data on practice sites.
"""
import fcntl
import json, secrets, sys, time, urllib.error, urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from lane import Lane, REPO, SUPPORT  # noqa: E402

RUNS = 2
TAB = ('--tab', 'w')


def uid():
    return secrets.token_hex(3)


class Session:
    """Umbra commands on the errand's tab, and reads of the page for checks."""

    def __init__(self, lane):
        self.lane = lane

    def u(self, *args, ok=True, timeout=60):
        return self.lane.umbra(*args, *TAB, ok=ok, timeout=timeout)

    def open(self, url):
        return self.u('open', url).stdout

    def fill(self, target, value):
        self.u('fill', target, value)

    def click(self, target):
        self.u('click', target)

    def text(self):
        return self.u('text').stdout

    def eval(self, js):
        out = self.u('eval', js, '--json').stdout
        return json.loads(out).get('value')

    def wait_text(self, text, timeout=20):
        self.u('wait', '--text', text, '--timeout', str(timeout), timeout=timeout + 10)

    def wait_js(self, js, timeout=20):
        self.u('wait', '--js', js, '--timeout', str(timeout), timeout=timeout + 10)

    def wait_idle(self):
        self.u('wait', '--idle', '--timeout', '30', timeout=40)


def http_json(url, body=None, jar=None, method=None, headers=None, tries=4):
    for i in range(tries):  # practice sites answer 502 now and then
        try:
            return http_json_once(url, body, jar, method, headers)
        except urllib.error.HTTPError as err:
            if err.code < 500 or i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


def http_json_once(url, body=None, jar=None, method=None, headers=None):
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar or CookieJar()))
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers={'Content-Type': 'application/json',
                                                                         'User-Agent': 'umbra-real-sites-bench', **(headers or {})})
    with opener.open(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw.strip() else None


# Each errand: setup(s) -> ctx; record(s, ctx) while recording; before(s, ctx) before each run;
# params(ctx) -> new values; check(s, ctx, params, result) -> True when the site shows the run's effect.

def quotes():
    o = 'https://quotes.toscrape.com'
    return dict(
        site='quotes', what='Flask-WTF login: CSRF token in a hidden input, session cookie',
        setup=lambda s: s.open(o + '/logout') and {},
        record=lambda s, c: (s.open(o + '/login'), s.fill('#username', 'alice'), s.fill('#password', 'pw-alice'),
                             s.click('input[type=submit]'), s.wait_text('Logout')),
        before=lambda s, c: s.open(o + '/logout'),
        params=lambda c: {'username': 'u' + uid(), 'password': 'p' + uid()},
        check=lambda s, c, p, r: 'Logout' in (s.open(o + '/'), s.text())[1])


def httpbin():
    o = 'https://httpbin.org'
    def record(s, c):
        s.open(o + '/forms/post')
        s.fill('[name=custname]', 'Zoë Ñandú')
        s.fill('[name=custtel]', '+1 555 0100')
        s.fill('[name=custemail]', 'zoe@example.com')
        s.u('check', 'input[value=medium]')
        s.u('check', 'input[value=bacon]')
        s.fill('[name=delivery]', '19:30')
        s.fill('[name=comments]', 'Ring twice & say "hi"\nsecond line 100%')
        s.click('text=Submit order')
        s.wait_text('"form"')

    def check(s, c, p, r):
        form = (r or {}).get('form', {})
        want = {**p, 'comments': p['comments'].replace('\n', '\r\n'), 'topping': 'bacon'}
        return all(form.get(k) == v for k, v in want.items())
    return dict(
        site='httpbin', what='plain form post: unicode, radio, checkbox, time, multi-line text; the echo is checked field by field',
        setup=lambda s: {}, record=record, before=lambda s, c: None,
        params=lambda c: {'custname': 'Grâce ' + uid(), 'custtel': '+44 20 7946 0' + uid()[:3], 'custemail': uid() + '@example.com',
                          'size': 'large', 'delivery': '08:15', 'comments': 'line one ' + uid() + '\nline two & "quotes"'},
        check=check)


def parabank():
    o = 'https://parabank.parasoft.com/parabank'
    fields = ['firstName', 'lastName', 'address.street', 'address.city', 'address.state', 'address.zipCode', 'phoneNumber', 'ssn']

    def record(s, c):
        s.open(o + '/register.htm')
        for f, v in zip(fields, ['Ada', 'Lovelace', '1 Main St', 'Springfield', 'OR', '97401', '5550100', '123-45-6789']):
            s.fill(f'[name="customer.{f}"]', v)
        name = 'umb' + uid()
        s.fill('[name="customer.username"]', name)
        s.fill('[name="customer.password"]', 'pw-' + name)
        s.fill('[name=repeatedPassword]', 'pw-' + name)
        s.click('input[value=Register]')
        s.wait_text('Your account was created successfully')

    def params(c):
        name = 'umb' + uid()
        values = dict(zip(['customer.' + f for f in fields], ['Grace', 'Hopper' + uid(), '2 Navy Way', 'Arlington', 'VA', '22201', '5550101', '987-65-4321']))
        return {**values, 'customer.username': name, 'repeatedPassword': 'pw-' + name}
    return dict(
        site='parabank', what='Spring MVC registration: the form page must be fetched first (session attributes)',
        setup=lambda s: s.open(o + '/logout.htm') and {}, record=record,
        before=lambda s, c: s.open(o + '/logout.htm'), params=params,
        check=lambda s, c, p, r: f"Welcome {p['customer.firstName']} {p['customer.lastName']}" in (s.open(o + '/overview.htm'), s.text())[1])


def parabank_account():
    o = 'https://parabank.parasoft.com/parabank'

    def setup(s):
        name = 'umb' + uid()
        s.open(o + '/logout.htm')
        s.open(o + '/register.htm')
        for f, v in [('firstName', 'Ada'), ('lastName', 'Accounts'), ('address.street', '1 Main'), ('address.city', 'X'),
                     ('address.state', 'OR'), ('address.zipCode', '1'), ('phoneNumber', '1'), ('ssn', '1'), ('username', name),
                     ('password', 'pw-' + name)]:
            s.fill(f'[name="customer.{f}"]', v)
        s.fill('[name=repeatedPassword]', 'pw-' + name)
        s.click('input[value=Register]')
        s.wait_text('Your account was created successfully')
        return {}

    def record(s, c):
        s.open(o + '/openaccount.htm')
        s.wait_js("document.querySelector('#fromAccountId option')")
        s.u('select', '#type', 'SAVINGS')
        s.click('input[value="Open New Account"]')
        s.wait_text('Account Opened')

    def check(s, c, p, r):
        new = (r or {}).get('id')
        s.open(o + '/overview.htm')
        s.wait_js("document.querySelector('#accountTable tbody tr a')")
        return new is not None and str(new) in s.text() and (r or {}).get('type') == p['type']
    return dict(
        site='parabank', name='open-account', what='a JSON API chain: customer id from the page script, the from-account from the accounts API, a select label for its value',
        setup=setup, record=record, before=lambda s, c: None, signout=lambda s: s.open(o + '/logout.htm'),
        params=lambda c: {'type': 'SAVINGS'}, check=check)


def aitest():
    o = 'https://automationintesting.online'

    def record(s, c):
        s.open(o + '/')
        s.wait_js("document.querySelector('#name')")
        s.fill('#name', 'Ada Umbra')
        s.fill('#email', 'ada.umbra@example.com')
        s.fill('#phone', '01234567890')
        s.fill('#subject', 'Testing a compiled form')
        s.fill('#description', 'Hello from an automated practice test, please ignore this message.')
        s.click('text=Submit')
        s.wait_text('Thanks for getting in touch')

    def check(s, c, p, r):
        jar = CookieJar()
        http_json(o + '/api/auth/login', {'username': 'admin', 'password': 'password'}, jar)
        messages = http_json(o + '/api/message', jar=jar)
        return any(m.get('name') == p['name'] and m.get('subject') == p['subject'] for m in messages.get('messages', []))
    return dict(
        site='aitest', what='React SPA posting JSON; checked in the admin inbox',
        setup=lambda s: {}, record=record, before=lambda s, c: None,
        params=lambda c: {'name': 'Run ' + uid(), 'email': uid() + '@example.com', 'phone': '0' + str(secrets.randbelow(10**10)).zfill(10),
                          'subject': 'Compiled run ' + uid(), 'description': 'Sent by a compiled program in a practice test, ' + uid()},
        check=check)


def orangehrm():
    o = 'https://opensource-demo.orangehrmlive.com/web/index.php'

    def record(s, c):
        s.open(o + '/auth/login')
        s.wait_js("document.querySelector('input[name=username]')")
        s.fill('input[name=username]', 'Admin')
        s.fill('input[name=password]', 'admin123')
        s.click('button[type=submit]')
        s.wait_js("location.pathname.endsWith('/dashboard/index')")

    def check(s, c, p, r):
        return '/dashboard/index' in s.open(o + '/dashboard/index')
    return dict(
        site='orangehrm', what='Vue login sent with form.submit(); the CSRF token is in a component attribute of the page as served',
        setup=lambda s: s.open(o + '/auth/logout') and {}, record=record,
        before=lambda s, c: s.open(o + '/auth/logout'),
        params=lambda c: {'username': 'Admin', 'password': 'admin123'}, check=check)


def the_internet():
    o = 'https://the-internet.herokuapp.com'

    def record(s, c):
        s.open(o + '/login')
        s.fill('#username', 'tomsmith')
        s.fill('#password', 'SuperSecretPassword!')
        s.click('button[type=submit]')
        s.wait_text('You logged into a secure area')
    return dict(
        site='the-internet', what='login whose failure is a redirect back to the form with HTTP 200 (the landing guard)',
        setup=lambda s: s.open(o + '/logout') and {}, record=record,
        before=lambda s, c: s.open(o + '/logout'),
        params=lambda c: {'username': 'tomsmith', 'password': 'SuperSecretPassword!'},
        check=lambda s, c, p, r: '/secure' in s.open(o + '/secure'),
        wrong={'username': 'tomsmith', 'password': 'not-the-password'})


def the_internet_retry():
    e = the_internet()
    o = 'https://the-internet.herokuapp.com'

    def record(s, c):  # an agent that gets the password wrong first, as agents do
        s.open(o + '/login')
        s.fill('#username', 'tomsmith')
        s.fill('#password', 'SuperSecretPasswrd')
        s.click('button[type=submit]')
        s.wait_text('Your password is invalid')
        s.fill('#username', 'tomsmith')  # the site clears both fields
        s.fill('#password', 'SuperSecretPassword!')
        s.click('button[type=submit]')
        s.wait_text('You logged into a secure area')
    return {**e, 'name': 'login-after-a-wrong-try', 'record': record,
            'what': 'the same login, recorded with a wrong password first: the turned-away try must not be in the program',
            'writes': 1}


def demoblaze():
    o, api = 'https://www.demoblaze.com', 'https://api.demoblaze.com'
    count = ("const tok = (document.cookie.match(/tokenp_=([^;]*)/) || [])[1]; const r = await fetch('" + api + "/viewcart', "
             "{method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({cookie: tok, flag: true})}); "
             "return (await r.json()).Items.filter(i => i.prod_id === 3).length")

    def setup(s):
        name = 'umb' + uid()
        s.open(o + '/')
        s.click('#signin2')
        s.wait_js("document.querySelector('#sign-username').offsetParent")
        s.fill('#sign-username', name)
        s.fill('#sign-password', 'pw-' + name)
        s.click('button[onclick="register()"]')
        s.wait_js("document.querySelector('#signInModal').style.display === 'none'", 30)
        s.open(o + '/')
        s.click('#login2')
        s.wait_js("document.querySelector('#loginusername').offsetParent")
        s.fill('#loginusername', name)
        s.fill('#loginpassword', 'pw-' + name)
        s.click('button[onclick="logIn()"]')
        s.wait_js("document.cookie.includes('tokenp_=')", 30)
        return {}

    def record(s, c):
        s.open(o + '/prod.html?idp_=3')
        s.wait_text('Add to cart')
        s.click('text=Add to cart')
        s.wait_idle()  # the add answers in a second or two, and its alert is accepted

    def before(s, c):
        s.open(o + '/')
        c['n'] = s.eval(count)

    def check(s, c, p, r):
        s.open(o + '/')
        return s.eval(count) == c['n'] + 1
    return dict(
        site='demoblaze', what='API on a sibling host (api.demoblaze.com, CORS), a session token cookie in the JSON body, a page-made UUID',
        setup=setup, record=record, before=before, params=lambda c: {}, check=check,
        signout=lambda s: (s.open(o + '/'), s.eval("document.cookie = 'tokenp_=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/'; return 1")))


def contacts():
    o = 'https://thinking-tester-contact-list.herokuapp.com'

    def setup(s):
        email = 'umb' + uid() + '@example.com'
        s.open(o + '/addUser')
        for k, v in [('#firstName', 'Ada'), ('#lastName', 'Umbra'), ('#email', email), ('#password', 'Pw-' + uid() + '!')]:
            s.fill(k, v)
        s.click('#submit')
        s.wait_js("location.pathname === '/contactList'")
        return {}

    def record(s, c):
        s.open(o + '/addContact')
        for k, v in [('#firstName', 'Grace'), ('#lastName', 'Hopper'), ('#birthdate', '1906-12-09'), ('#email', 'grace@example.com'), ('#city', 'Arlington')]:
            s.fill(k, v)
        s.click('#submit')
        s.wait_js("location.pathname === '/contactList'")

    def check(s, c, p, r):
        s.open(o + '/contactList')
        got = s.eval("const t = document.cookie.match(/token=([^;]*)/)[1]; const r = await fetch('/contacts', {headers: {Authorization: 'Bearer ' + t}}); "
                     "return (await r.json()).map(c => c.firstName + ' ' + c.lastName + ' ' + c.city)")
        return f"{p['firstName']} {p['lastName']} {p['city']}" in got
    return dict(
        site='contacts', what='REST API with Authorization: Bearer <token cookie>',
        setup=setup, record=record, before=lambda s, c: None, signout=lambda s: (s.open(o + '/contactList'), s.click('#logout')),
        params=lambda c: {'firstName': 'Run' + uid(), 'lastName': 'Contact', 'birthdate': '1970-01-01', 'email': uid() + '@example.com', 'city': 'Town' + uid()},
        check=check)


def demoqa():
    o = 'https://demoqa.com'
    isbn = '9781449331818'
    books = ("const c = Object.fromEntries(document.cookie.split(';').map(x => x.trim().split('='))); "
             "const r = await fetch('/Account/v1/User/' + c.userID, {headers: {Authorization: 'Bearer ' + c.token}}); "
             "return (await r.json()).books.map(b => b.isbn)")
    drop = ("const c = Object.fromEntries(document.cookie.split(';').map(x => x.trim().split('='))); "
            "const r = await fetch('/BookStore/v1/Book', {method: 'DELETE', headers: {Authorization: 'Bearer ' + c.token, 'Content-Type': 'application/json'}, "
            "body: JSON.stringify({isbn: '" + isbn + "', userId: c.userID})}); return r.status")

    def setup(s):
        name, pw = 'umb' + uid(), 'Pw-' + uid() + '-9!'
        http_json(o + '/Account/v1/User', {'userName': name, 'password': pw})
        s.open(o + '/login')
        s.fill('#userName', name)
        s.fill('#password', pw)
        s.click('#login')
        s.wait_js("location.pathname === '/profile'", 30)
        return {}

    def record(s, c):
        s.open(o + '/books?search=' + isbn)
        s.wait_text('Add To Your Collection')
        s.click('text=Add To Your Collection')
        s.wait_idle()

    def before(s, c):
        s.open(o + '/profile')
        s.eval(drop)

    def check(s, c, p, r):
        return isbn in s.eval(books)
    return dict(
        site='demoqa', what='bookstore API: Authorization: Bearer <token cookie>, the user id from another cookie',
        setup=setup, record=record, before=before, params=lambda c: {}, check=check,
        signout=lambda s: (s.open(o + '/profile'), s.eval("for (const k of ['token', 'userID', 'userName', 'expires']) "
                                                          "document.cookie = k + '=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/'; return 1")))


def demoqa_login():
    o = 'https://demoqa.com'
    out = ("for (const k of ['token', 'userID', 'userName', 'expires']) "
           "document.cookie = k + '=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/'; return 1")

    def setup(s):
        name, pw = 'umb' + uid(), 'Pw-' + uid() + '-9!'
        http_json(o + '/Account/v1/User', {'userName': name, 'password': pw})
        return {'name': name, 'pw': pw}

    def record(s, c):
        s.open(o + '/login')
        s.fill('#userName', c['name'])
        s.fill('#password', c['pw'])
        s.click('#login')
        s.wait_js("location.pathname === '/profile'", 30)

    def before(s, c):
        s.open(o + '/profile')
        s.eval(out)

    def check(s, c, p, r):
        s.open(o + '/profile')
        s.wait_idle()
        return c['name'] in s.text() and 'not logged' not in s.text()
    return dict(
        site='demoqa', name='login', what='a sign-in whose page stores the answer\'s token in cookies (one URL-encoded): the run must leave the browser signed in',
        setup=setup, record=record, before=before, params=lambda c: {'userName': c['name'], 'password': c['pw']}, check=check)


def notes_login():
    o = 'https://practice.expandtesting.com/notes'

    def setup(s):
        email, pw = 'umb' + uid() + '@example.com', 'Pw-' + uid()
        http_json(o + '/api/users/register', {'name': 'Ada Umbra', 'email': email, 'password': pw})
        return {'email': email, 'pw': pw}

    def record(s, c):
        s.open(o + '/app/login')
        s.wait_js("document.querySelector('#email')")
        s.fill('#email', c['email'])
        s.fill('#password', c['pw'])
        s.click('button[type=submit]')
        s.wait_js("localStorage.getItem('token')", 30)

    def before(s, c):
        s.open(o + '/app')
        s.eval("localStorage.removeItem('token'); return 1")

    def check(s, c, p, r):
        s.open(o + '/app')
        s.wait_idle()
        return 'Logout' in s.text()
    return dict(
        site='notes', name='login', what='a sign-in whose page keeps the answer\'s token in localStorage: the run must leave the app signed in',
        setup=setup, record=record, before=before, params=lambda c: {'email': c['email'], 'password': c['pw']}, check=check)


def notes():
    o = 'https://practice.expandtesting.com/notes'

    def setup(s):
        email, pw = 'umb' + uid() + '@example.com', 'Pw-' + uid()
        http_json(o + '/api/users/register', {'name': 'Ada Umbra', 'email': email, 'password': pw})
        s.open(o + '/app/login')
        s.wait_js("document.querySelector('#email')")
        s.fill('#email', email)
        s.fill('#password', pw)
        s.click('button[type=submit]')
        s.wait_js("localStorage.getItem('token')", 30)
        return {}

    def record(s, c):
        s.open(o + '/app')
        s.wait_text('Add Note')
        s.click('text=+ Add Note')
        s.wait_js("document.querySelector('input[name=title]')")
        s.u('select', 'select[name=category]', 'Work')
        s.fill('input[name=title]', 'Umbra recorded note')
        s.fill('textarea[name=description]', 'written while recording')
        s.click('button[data-testid=note-submit]')
        s.wait_text('Umbra recorded note')

    def check(s, c, p, r):
        s.open(o + '/app')
        got = s.eval("const r = await fetch('/notes/api/notes', {headers: {'x-auth-token': localStorage.getItem('token')}}); "
                     "return (await r.json()).data.map(n => n.title + '|' + n.category)")
        return f"{p['title']}|{p['category']}" in got
    return dict(
        site='notes', what='React app: x-auth-token from localStorage, socket.io traffic alongside',
        setup=setup, record=record, before=lambda s, c: None,
        signout=lambda s: (s.open(o + '/app'), s.eval("localStorage.removeItem('token'); return 1")),
        params=lambda c: {'title': 'Run note ' + uid(), 'description': 'compiled ' + uid(), 'category': 'Personal'},
        check=check)


def axshop():
    o = 'https://automationexercise.com'

    def record(s, c):
        email = 'umb' + uid() + '@example.com'
        s.open(o + '/login')
        s.fill('[data-qa=signup-name]', 'Ada Umbra')
        s.fill('[data-qa=signup-email]', email)
        s.click('[data-qa=signup-button]')
        s.wait_js("document.querySelector('#password')")
        s.u('check', '#id_gender2')
        s.fill('#password', 'Pw-' + email)
        s.u('select', '#days', '10')
        s.u('select', '#months', 'December')
        s.u('select', '#years', '1990')
        s.u('check', '#newsletter')
        for k, v in [('#first_name', 'Ada'), ('#last_name', 'Umbra'), ('#company', 'Umbra Labs'), ('#address1', '1 Infinite Loop')]:
            s.fill(k, v)
        s.u('select', '#country', 'Canada')
        for k, v in [('#state', 'BC'), ('#city', 'Vancouver'), ('#zipcode', 'V5K0A1'), ('#mobile_number', '6045550100')]:
            s.fill(k, v)
        s.click('[data-qa=create-account]')
        s.wait_js("location.pathname === '/account_created'")
        s.open(o + '/delete_account')

    def params(c):
        email = 'umb' + uid() + '@example.com'
        return {'name': 'Grace ' + uid(), 'email': email, 'title': 'Mrs', 'password': 'Pw-' + email, 'days': '9', 'months': 'December',
                'years': '1906', 'first_name': 'Grace', 'last_name': 'Run', 'company': 'Navy', 'address1': '2 Navy Way',
                'country': 'United States', 'state': 'VA', 'city': 'Arlington', 'zipcode': '22201', 'mobile_number': '7035550100'}

    def check(s, c, p, r):
        ok = f"Logged in as {p['name']}" in (s.open(o + '/'), s.text())[1]
        s.open(o + '/delete_account')  # practice data: the account is removed again
        return ok
    return dict(
        site='axshop', what='Django two-step signup: CSRF per form, selects by label, a checkbox, a radio, Cloudflare beacons alongside',
        setup=lambda s: s.open(o + '/logout') and {}, record=record,
        before=lambda s, c: s.open(o + '/logout'), params=params, check=check)


def saucedemo():
    o = 'https://www.saucedemo.com'

    def record(s, c):
        s.open(o + '/')
        s.fill('#user-name', 'standard_user')
        s.fill('#password', 'secret_sauce')
        s.click('#login-button')
        s.wait_js("location.pathname === '/inventory.html'")
        s.click('#add-to-cart-sauce-labs-backpack')
    return dict(
        site='saucedemo', what='a shop that keeps its cart in the browser: nothing is sent, so there is nothing to compile',
        setup=lambda s: {}, record=record, before=lambda s, c: None, params=lambda c: {}, check=lambda s, c, p, r: False,
        expect='refused')


DOMAINS = ['quotes.toscrape.com', 'httpbin.org', 'parabank.parasoft.com', 'automationintesting.online', 'opensource-demo.orangehrmlive.com',
           'the-internet.herokuapp.com', 'demoblaze.com', 'thinking-tester-contact-list.herokuapp.com', 'demoqa.com',
           'practice.expandtesting.com', 'automationexercise.com', 'saucedemo.com']
ERRANDS = {f.__name__.replace('_', '-'): f for f in [quotes, httpbin, parabank, parabank_account, aitest, orangehrm, the_internet,
                                                     the_internet_retry, demoblaze, contacts, demoqa, demoqa_login, notes, notes_login,
                                                     axshop, saucedemo]}


def stopped(lane, wait=8):
    """Waits for the profile's daemon to let go of its cookie store, as it exits."""
    with open(SUPPORT / f'store-{lane.profile}.lock', 'a') as f:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fcntl.flock(f, fcntl.LOCK_UN)
            except BlockingIOError:
                if time.monotonic() > end:
                    raise
                time.sleep(0.1)


def one(lane, key):
    e = ERRANDS[key]()
    s = Session(lane)
    site, name = e['site'], e.get('name', key)
    out = {'errand': key, 'what': e['what']}
    said = []  # everything compile and run printed, scanned for the site's secrets at the end

    def umbra(*args):
        r = lane.umbra(*args, ok=False)
        said.append(r.stdout + r.stderr)
        return r
    try:
        ctx = e['setup'](s) or {}
    except Exception as err:  # the site, not the compiler
        return {**out, 'outcome': 'setup failed', 'why': str(err)[-400:]}
    if TAB[1] not in [line[2:].split('\t')[0] for line in lane.umbra('tabs').stdout.splitlines()]:
        lane.umbra('open', 'about:blank', *TAB)
    lane.umbra('compile', 'start', site, *TAB)  # an alert the errand raises is accepted, Umbra's default
    try:
        e['record'](s, ctx)
    except Exception as err:
        lane.umbra('compile', 'stop', name, *TAB, ok=False)
        return {**out, 'outcome': 'setup failed', 'why': 'recording: ' + str(err)[-400:]}
    stop = umbra('compile', 'stop', name, *TAB, '--json')
    if stop.returncode != 0:
        why = stop.stderr.strip()[-500:]
        return {**out, 'outcome': 'refused', 'why': why, 'as_expected': e.get('expect') == 'refused'}
    got = json.loads(stop.stdout)
    program = json.loads((SUPPORT / f'programs-{lane.profile}.json').read_text())[site][name]
    out['params'] = [p['name'] for p in got['params']]
    out['steps'] = [f"{st['method']} {st['path']}" for st in got['steps']]
    out['as_expected'] = e.get('expect') != 'refused' and ('writes' not in e or
                                                           sum(st['kind'] == 'write' for st in got['steps']) == e['writes'])
    sent_params = [e.get('wrong', {})]

    def attempt(when):
        p = e['params'](ctx)
        sent_params.append(p)
        e['before'](s, ctx)
        dry = umbra('run', site, name, '--params', json.dumps(p), '--json')
        t = time.monotonic()
        r = umbra('run', site, name, '--params', json.dumps(p), '--commit', '--json')
        run = {'when': when, 'dry_exit': dry.returncode, 'exit': r.returncode, 'run_s': round(time.monotonic() - t, 3)}
        if r.returncode != 0:
            run['error'] = r.stderr.strip()[-300:]
            run['outcome'] = 'safe failure'
            return run
        result = json.loads(r.stdout).get('result')
        try:
            run['outcome'] = 'scored' if e['check'](s, ctx, p, result) else 'silent wrong'
        except Exception as err:  # the check could not read the site: no verdict either way
            run['outcome'], run['check_error'] = 'check failed', str(err)[-300:]
        return run
    runs = [attempt(f'run {i + 1}') for i in range(RUNS)]
    # A daemon exits when idle; the next run starts a new one. Sites in the sites file keep their session
    # (Umbra reads the file as it stops). Listed sites also get sign-in wall checks, so only for the stop.
    sites = Path(lane.env['UMBRA_SITES'])
    sites.write_text(json.dumps([{'name': d, 'domain': d, 'login': f'https://{d}/umbra-bench-no-login', 'keepSession': True} for d in DOMAINS]))
    lane.umbra('stop')
    stopped(lane)  # the daemon reads the sites file after it answers `stop`
    sites.write_text('[]')
    s.u('open', program['origin'] + '/')  # the new daemon has no tabs
    runs.append(attempt('after a daemon restart'))
    out['runs'] = runs
    if 'wrong' in e:  # a run the site turns away must not exit 0
        e['before'](s, ctx)
        r = umbra('run', site, name, '--params', json.dumps(e['wrong']), '--commit', '--json')
        out['turned_away'] = {'exit': r.returncode, 'error': r.stderr.strip()[-200:]}
    # The site's secrets, compared here and never printed: no cookie or stored value may appear in the
    # program or in anything compile and run said (AGENTS.md rule 6).
    s.open(program['origin'] + '/')
    program = (SUPPORT / f'programs-{lane.profile}.json').read_text()
    held = s.eval("const v = document.cookie.split(';').map(p => p.slice(p.indexOf('=') + 1).trim()); "
                  "for (let i = 0; i < localStorage.length; i++) v.push(localStorage.getItem(localStorage.key(i))); "
                  "return v.filter(x => x && x.length >= 8)") or []
    # A value the caller passed (a username the site also keeps as a cookie) is the caller's to see.
    passed = {str(v) for p in sent_params for v in p.values()}
    held = [v for v in held if v not in passed]
    out['secrets_checked'] = len(held)
    out['leaks'] = sum(1 for v in held if v in program or any(v in t for t in said))
    if 'signout' in e:  # signed out, a program that needs the session must not report success
        e['signout'](s)
        r = umbra('run', site, name, '--params', json.dumps(e['params'](ctx)), '--commit', '--json')
        out['signed_out'] = {'exit': r.returncode, 'healed': r.returncode == 0 and json.loads(r.stdout).get('healed', False),
                             'error': r.stderr.strip()[-200:]}
    kinds = {r['outcome'] for r in runs}
    out['outcome'] = next((k for k in ('silent wrong', 'check failed', 'safe failure') if k in kinds), 'scored')
    if 'turned_away' in out and out['turned_away']['exit'] == 0:
        out['outcome'] = 'silent wrong'
    if out.get('leaks'):
        out['outcome'] = 'leak'
    return out


def main():
    keys = [a for a in sys.argv[1:] if not a.startswith('--') and a in ERRANDS] or list(ERRANDS)
    out_path = Path(sys.argv[sys.argv.index('--out') + 1]) if '--out' in sys.argv else REPO / 'docs/evaluation/compile/real.json'
    results = []
    with Lane(site=None) as lane:
        lane.env['UMBRA_IDLE'] = '600'
        sites = Path(lane.agents) / 'sites.json'
        sites.write_text('[]')
        lane.env['UMBRA_SITES'] = str(sites)
        for key in keys:
            t = time.monotonic()
            r = one(lane, key)
            r['errand_s'] = round(time.monotonic() - t, 1)
            print(json.dumps({k: r.get(k) for k in ('errand', 'outcome', 'params', 'why', 'turned_away', 'signed_out', 'secrets_checked', 'leaks')}), flush=True)
            for run in r.get('runs', []):
                print('   ', json.dumps(run), flush=True)
            results.append(r)
    tally = {}
    for r in results:
        tally[r['outcome']] = tally.get(r['outcome'], 0) + 1
    print(json.dumps(tally))
    if '--out' in sys.argv or len(keys) == len(ERRANDS):
        out_path.write_text(json.dumps({'when': time.strftime('%Y-%m-%d %H:%M'), 'runs_per_errand': RUNS, 'tally': tally,
                                        'errands': results}, indent=1) + '\n')
    sys.exit(1 if any(r['outcome'] in ('silent wrong', 'leak') or not r.get('as_expected', True) for r in results) else 0)


if __name__ == '__main__':
    main()

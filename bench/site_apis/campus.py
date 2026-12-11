"""Campus fixture: a signed-in course site whose data spans pages. Writes campus.json beside this file
(its URL and the expected answer), prints the URL and serves until killed.
    python3 campus.py &"""
import datetime, json, sys, time
sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parents[2] / 'tests'))
from server import Server

today = datetime.date.today()
d = lambda n: (today + datetime.timedelta(days=n)).isoformat() + 'T23:59:00Z'
COURSES = [{'id': 341, 'name': 'ELEC 341 Systems'}, {'id': 315, 'name': 'ELEC 315 Circuits'}, {'id': 250, 'name': 'CIVL 250 Mechanics'}, {'id': 342, 'name': 'ELEC 342 Signals'}]
ASSIGN = {
    341: [{'id': 9001, 'name': 'Lab 6 report', 'due_at': d(2), 'points': 20}, {'id': 9002, 'name': 'Quiz 4', 'due_at': d(12), 'points': 10}],
    315: [{'id': 9101, 'name': 'Problem set 8', 'due_at': d(5), 'points': 30}, {'id': 9102, 'name': 'Midterm review', 'due_at': d(-3), 'points': 0}],
    250: [{'id': 9201, 'name': 'Truss design', 'due_at': d(9), 'points': 50}],
    342: [{'id': 9301, 'name': 'Filter lab', 'due_at': d(6), 'points': 25}, {'id': 9302, 'name': 'Reading 7', 'due_at': d(1), 'points': 5}],
}
srv = Server()
srv.page('/robots.txt', 'User-agent: *\n', ctype='text/plain')
srv.page('/login', '<title>Signed in</title><a href="/dashboard">Dashboard</a>', headers=[('Set-Cookie', 'sid=s1; Path=/')])
def signed(h, body, ctype='application/json'):
    if h.req.cookies.get('sid') != 's1':
        return h.reply(401, '{"error":"unauthorized"}', 'application/json') if ctype == 'application/json' else h.redirect('/login')
    h.reply(200, body, ctype)
NAV = '<nav><a href="/dashboard">Dashboard</a> <a href="/logout">Log out</a></nav>'
srv.route('/dashboard')(lambda h: signed(h, f'''<title>Dashboard · Campus</title>{NAV}<h1>Dashboard</h1><ul id=c></ul>
<script>fetch('/api/v1/courses').then(r => r.json()).then(cs => {{ for (const c of cs) {{ const li = document.createElement('li');
li.innerHTML = `<a href="/courses/${{c.id}}">${{c.name}}</a>`; document.getElementById('c').append(li) }} }})</script>''', 'text/html'))
for cid in ASSIGN:
    srv.route(f'/courses/{cid}')(lambda h, cid=cid: signed(h, f'''<title>Course · Campus</title>{NAV}<h1>Course {cid}</h1><table id=a></table>
<a href="/courses/{cid}/grades">Grades</a>
<script>fetch('/api/v1/courses/{cid}/assignments?per_page=50').then(r => r.json()).then(as => {{ for (const a of as) {{
document.getElementById('a').insertAdjacentHTML('beforeend', `<tr><td>${{a.name}}</td><td>${{a.due_at}}</td></tr>`) }} }})</script>''', 'text/html'))
    srv.route(f'/courses/{cid}/grades')(lambda h, cid=cid: signed(h, f'<title>Grades · Campus</title>{NAV}<p>No grades yet</p>', 'text/html'))
    srv.route(f'/api/v1/courses/{cid}/assignments')(lambda h, cid=cid: signed(h, json.dumps(ASSIGN[cid])))
srv.route('/api/v1/courses')(lambda h: signed(h, json.dumps(COURSES)))
srv.route('/logout')(lambda h: h.reply(200, '<title>Logged out</title>', headers=[('Set-Cookie', 'sid=; Max-Age=0; Path=/')]))
expected = sorted((c['name'], a['name']) for c in COURSES for a in ASSIGN[c['id']] if 0 <= (datetime.date.fromisoformat(a['due_at'][:10]) - today).days <= 7)
json.dump({'url': srv.base, 'expected': expected}, open(__import__('pathlib').Path(__file__).with_name('campus.json'), 'w'))
print(srv.base, flush=True)
while True: time.sleep(3600)

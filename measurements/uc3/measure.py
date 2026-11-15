"""Measured behavior of StudyFlow (UC.3 Generate Study Plan) for baseline and alternative scenarios.
30 paired input sets; each set run once per scenario in a fresh browser context.

Uses the team's ORIGINAL demo file unchanged. The demo's functions are private (inside one
closure), so at load time this script adds one read-only line in memory, just before the
closure ends, that exposes existing functions as window.__SF. Nothing is written to disk and
no planning, ranking, or storage code is changed.

Requires: pip install playwright && playwright install chromium
Run:  python measure.py studyflow_demo_3.0.html measured_runs.json [N]
      python measure.py studyflow_demo_3.0.html measured_boundaries.json [N] --boundaries

--boundaries also times every Student <-> StudyFlow System message of the UC.3 sequence diagram
through the product's own UI (nav buttons, form buttons, Regenerate): 'sync' = synchronous handler
time, 'frame' = time until the next rendered frame (double requestAnimationFrame), i.e. including
layout and paint. The result is stored per run under 'boundary'."""
import json, os, random, sys
from datetime import datetime, timedelta
from playwright.sync_api import sync_playwright

ARGS = [a for a in sys.argv[1:] if not a.startswith('--')]
BOUNDARIES = '--boundaries' in sys.argv
APP = ARGS[0]              # original studyflow demo (unmodified)
OUT = ARGS[1]
N = int(ARGS[2]) if len(ARGS) > 2 else 30

# ---- runtime test hook (in memory only) ----
HOOK = ("window.__SF={get state(){return state},user,remaining,slots,getRanked,makePlan,totals,"
        "renderAll,persist,change,recalculate,showView,KEY,get plan(){return plan}};")
_src = open(APP, encoding='utf-8').read()
assert _src.count('})();') == 1, 'expected one closure end in the demo'
HTML = _src.replace('})();', HOOK + '\n})();')
URL = 'http://studyflow.test/'
REPS = 25          # repeated invocations per stage -> per-invocation mean (timer resolution)
CHROME = os.environ.get('SF_CHROME')   # optional path to a specific Chromium; default = Playwright's bundled one

INIT = """
window.__saves=0;
const _set=Storage.prototype.setItem;
Storage.prototype.setItem=function(k,v){if(k==='studyflow_demo_v3')window.__saves++;return _set.call(this,k,v)};
"""

def local(dt):
    return dt.strftime('%Y-%m-%dT%H:%M')

def inputs(i, rng):
    now = datetime.now().replace(second=0, microsecond=0)
    dl = (now + timedelta(days=rng.randint(1, 6))).replace(hour=rng.choice([12, 17, 21, 23]), minute=0)
    cs = (now + timedelta(days=rng.randint(1, 6))).replace(hour=rng.randint(9, 19), minute=rng.choice([0, 30]))
    ce = cs + timedelta(minutes=rng.choice([30, 60, 90, 120]))
    return dict(user='alex' if i % 2 == 0 else 'maya',
                name=f'Measured task {i+1:02d}', deadline=local(dl), minutes=rng.choice(range(60, 315, 15)),
                ctitle=f'Commitment {i+1:02d}', cstart=local(cs), cend=local(ce))

STAGES = r"""
async (REPS) => {
  const S=window.__SF, t=()=>performance.now(), m=(f)=>{const a=t();for(let i=0;i<REPS;i++)f();return (t()-a)/REPS};
  return {
    s36: m(()=>{S.slots(S.state);S.user().tasks.map(S.remaining)}),
    s37: m(()=>S.getRanked()),
    s38: m(()=>S.makePlan()),
    s39: m(()=>S.renderAll()),
    s312: m(()=>localStorage.setItem(S.KEY+'_probe',JSON.stringify(S.state))),
  };
}"""

CHECK = r"""
() => {
  const S=window.__SF,p=S.plan,u=S.user(),sl=S.slots(S.state);
  let overlap=0,outside=0,late=0;
  const b=[...p.blocks].sort((a,c)=>a.start-c.start);
  for(let i=1;i<b.length;i++) if(b[i].start<b[i-1].end) overlap++;
  for(const x of b){ if(!sl.some(s=>x.start>=s.start&&x.end<=s.end)) outside++;
    const tk=u.tasks.find(t=>t.id===x.taskId); if(tk&&x.end>new Date(tk.deadline)) late++; }
  return {blocks:b.length, scheduled:b.reduce((a,x)=>a+x.duration,0),
          shortfall:p.shortfalls.reduce((a,x)=>a+x.minutes,0), overlap, outside, late,
          sig: b.map(x=>x.name+'|'+(+x.start)+'|'+x.duration).join(';')+'#'+p.shortfalls.map(x=>x.name+x.minutes).join(';'),
          tasks:u.tasks.length};
}"""

def timed(page, js):
    return page.evaluate("(code)=>{const a=performance.now();(new Function(code))();return performance.now()-a}", js)

FRAME = '''async (code)=>{const a=performance.now();(new Function(code))();const s=performance.now()-a;
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));return [s, performance.now()-a]}'''

NAV = "document.querySelector('.nav button[data-view=\"%s\"]').click()"

def fill_task(d):
    return f"""{{const $=id=>document.getElementById(id);$('taskName').value={json.dumps(d['name'])};
$('taskDeadline').value='{d['deadline']}';$('taskMinutes').value='{d['minutes']}';$('taskCompleted').value='0';}}"""

def fill_commit(d):
    return f"""{{const $=id=>document.getElementById(id);$('commitTitle').value={json.dumps(d['ctitle'])};
$('commitStart').value='{d['cstart']}';$('commitEnd').value='{d['cend']}';}}"""

def run(browser, d, scen):
    ctx = browser.new_context(viewport={'width': 1440, 'height': 900}, timezone_id='America/New_York')
    ctx.add_init_script(INIT)
    ctx.route(URL, lambda route: route.fulfill(body=HTML, content_type='text/html'))
    page = ctx.new_page()
    page.goto(URL)
    page.wait_for_function('window.__SF!==undefined')
    page.wait_for_timeout(450)
    page.evaluate("()=>{const g=document.getElementById('skipGuide');if(g&&document.getElementById('guideModal').classList.contains('open'))g.click()}")
    if d['user'] != 'alex':
        page.select_option('#userSelect', d['user'])
    page.evaluate("()=>{window.__saves=0}")
    r = {'scenario': scen, 'user': d['user']}
    if BOUNDARIES:
        return run_boundaries(page, ctx, d, scen, r)
    page.evaluate("()=>window.__SF.showView('tasks')")            # UC.3.1 initiate
    if scen == 'baseline':
        r['uc32'] = timed(page, "document.getElementById('addTask').click()")          # request task info
        page.evaluate("(c)=>new Function(c)()", fill_task(d))                          # UC.3.3 (scripted student)
        r['submit_task'] = timed(page, "document.getElementById('taskForm').requestSubmit()")
        page.evaluate("()=>window.__SF.showView('availability')")
        r['uc34'] = timed(page, "document.getElementById('addCommit').click()")        # request availability
        page.evaluate("(c)=>new Function(c)()", fill_commit(d))                        # UC.3.5 (scripted student)
        r['submit_avail'] = timed(page, "document.getElementById('commitForm').requestSubmit()")
        r['uca1'] = 0.0
        r['input_processing'] = r['submit_task'] + r['submit_avail']
    else:
        # UC.3.2 Request Planning Information: both input groups presented together
        r['uc32'] = timed(page, "document.getElementById('addTask').click();document.getElementById('addCommit').click()")
        r['uc34'] = 0.0
        page.evaluate("(c)=>new Function(c)()", fill_task(d) + fill_commit(d))         # UC.3.3 combined entry
        r['uca1'] = page.evaluate("""()=>{const a=performance.now();let ok;for(let i=0;i<%d;i++){const $=id=>document.getElementById(id);
            ok=$('taskForm').checkValidity()&&$('commitForm').checkValidity()&&new Date($('commitEnd').value)>new Date($('commitStart').value);}
            window.__valid=ok;return (performance.now()-a)/%d}""" % (REPS, REPS))
        assert page.evaluate("()=>window.__valid")
        batch = f"""const S=window.__SF,$=id=>document.getElementById(id);
          const minutes=+$('taskMinutes').value;
          const task={{id:'t'+Date.now(),name:$('taskName').value.trim(),deadline:new Date($('taskDeadline').value).toISOString(),minutes,completed:0,status:'todo',importance:2,energy:'medium',difficulty:2}};
          const c={{id:'c'+Date.now(),title:$('commitTitle').value.trim(),start:new Date($('commitStart').value).toISOString(),end:new Date($('commitEnd').value).toISOString(),type:'Class'}};
          S.change(()=>{{S.user().tasks.push(task);S.user().commitments.push(c)}},'Planning inputs saved.');
          $('taskModal').classList.remove('open');$('commitModal').classList.remove('open');"""
        r['input_processing'] = timed(page, batch)
    page.evaluate("()=>window.__SF.showView('plan')")
    r['regenerate'] = timed(page, "document.getElementById('regenerate').click()")   # UC.3.6-3.9 via product button
    r['replans'] = page.evaluate("()=>window.__saves")
    r.update(page.evaluate(STAGES, REPS))
    r.update(page.evaluate(CHECK))
    r['system_total'] = r['uc32'] + r['uc34'] + r['uca1'] + r['input_processing'] + r['regenerate']
    ctx.close()
    return r

def run_boundaries(page, ctx, d, scen, r):
    """Every participant-boundary message of the UC.3 sequence diagram, through the product UI."""
    B = {}
    def step(name, js):
        s, f = page.evaluate(FRAME, js); B[name] = {'sync': s, 'frame': f}
    step('uc31_initiate', NAV % 'tasks')                                   # Student -> System
    if scen == 'baseline':
        step('uc32_request_tasks', "document.getElementById('addTask').click()")       # System -> Student
        page.evaluate("(c)=>new Function(c)()", fill_task(d))                          # student entry (scripted)
        step('uc33_provide_tasks', "document.getElementById('taskForm').requestSubmit()")  # Student -> System
        step('uc34_request_availability', NAV % 'availability' + ";document.getElementById('addCommit').click()")
        page.evaluate("(c)=>new Function(c)()", fill_commit(d))
        step('uc35_provide_availability', "document.getElementById('commitForm').requestSubmit()")
    else:
        step('uc32_request_planning_info', "document.getElementById('addTask').click();document.getElementById('addCommit').click()")
        page.evaluate("(c)=>new Function(c)()", fill_task(d) + fill_commit(d))
        step('uc33_provide_tasks_and_availability', """const S=window.__SF,$=id=>document.getElementById(id);
          if(!($('taskForm').checkValidity()&&$('commitForm').checkValidity()&&new Date($('commitEnd').value)>new Date($('commitStart').value))) throw new Error('invalid');
          const minutes=+$('taskMinutes').value;
          const task={id:'t'+Date.now(),name:$('taskName').value.trim(),deadline:new Date($('taskDeadline').value).toISOString(),minutes,completed:0,status:'todo',importance:2,energy:'medium',difficulty:2};
          const c={id:'c'+Date.now(),title:$('commitTitle').value.trim(),start:new Date($('commitStart').value).toISOString(),end:new Date($('commitEnd').value).toISOString(),type:'Class'};
          S.change(()=>{S.user().tasks.push(task);S.user().commitments.push(c)},'Planning inputs saved.');
          $('taskModal').classList.remove('open');$('commitModal').classList.remove('open');""")  # includes UC.3.A1
    step('uc39_present_plan', NAV % 'plan' + ";document.getElementById('regenerate').click()")  # System -> Student
    B['uc311_confirm'] = None        # no confirm control in the product (see report Table 10-4)
    r['boundary'] = B
    r['replans'] = page.evaluate("()=>window.__saves")
    r.update(page.evaluate(CHECK))
    ctx.close()
    return r


rng = random.Random(5151)
sets = [inputs(i, rng) for i in range(N)]
rows = []
with sync_playwright() as p:
    br = p.chromium.launch(executable_path=CHROME, args=['--no-sandbox']) if CHROME else p.chromium.launch()
    for i, d in enumerate(sets):
        for scen in ('baseline', 'alternative'):
            r = run(br, d, scen); r['run'] = i + 1; r['inputs'] = d
            rows.append(r)
        print(i + 1, end=' ', flush=True)
    br.close()
json.dump(rows, open(OUT, 'w'), indent=1, default=str)
print('\nsaved', len(rows))

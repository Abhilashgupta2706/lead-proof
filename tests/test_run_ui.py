"""The Home, Replies and Advanced screens in a real Chromium against the live panel server, with a fake runner in place of the engine.
Also: the Apps Script and static builds must not carry any of it."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from leadproof import panel, resetops
from test_send import ready  # noqa: F401  (fixture: leads, drafts)

ROOT = Path(__file__).resolve().parents[1]

JS = r'''
const {chromium}=require('playwright');
(async()=>{const url=process.argv[2];const out=[],errs=[];const b=await chromium.launch();
 for(const w of [360,1300]){
  const p=await b.newPage({viewport:{width:w,height:900}});p.on('pageerror',e=>errs.push(w+': '+String(e)));p.on('console',m=>{if(m.type()==='error')errs.push(w+': '+m.text())});
  await p.goto(url);const nav=w<960?'#bottom':'#tabs';
  await p.waitForSelector(nav+' button:has-text("Home")');
  const first=await p.locator(nav+' button').first().innerText();if(!/Home/.test(first))out.push('Home not first: '+first);
  await p.waitForSelector('h2:has-text("Home")');
  if(w===1300){
   await p.click('button:has-text("Preview only")');await p.waitForSelector('#jobbox .tag:has-text("running")');
   const shown=await p.locator('#jobbox').innerText();if(!/dry-run/.test(shown)&&!/Running/.test(shown))out.push('job did not show the dry run: '+shown.slice(0,200));
   if(!/ARGS run --dry-run/.test(shown)){await p.waitForTimeout(1500)}
   await p.click('button:has-text("Stop this job")');await p.waitForSelector('#jobbox .tag:has-text("cancelled")');
   await p.click('button:has-text("Save a backup now")');await p.waitForSelector('#jobbox .tag:has-text("done")');
   await p.click('#jobbox summary:has-text("full output")');const t=await p.locator('#jobbox').innerText();if(!/ARGS backup zip/.test(t))out.push('backup job output missing: '+t.slice(0,200));
   const s1=await p.evaluate(()=>jobSummary({status:'done',key:'run',text:'[lookup] x\n{"dry_run": true, "planned_fetches": 2, "tasks":[{"segment":"clinics"}], "search_skipped_no_key":["BRAVE_SEARCH_API_KEY"]}'}));
   if(!/Preview only/.test(s1)||!/Find leads and save/.test(s1)||!/BRAVE_SEARCH_API_KEY/.test(s1))out.push('dry-run summary wrong: '+s1);
   const s2=await p.evaluate(()=>jobSummary({status:'done',key:'run',text:'{"new_leads": 3, "prospects": 5, "pages": 12, "errors": 0}'}));
   if(!/3 new leads/.test(s2)||!/12 pages/.test(s2)||/Preview/.test(s2))out.push('real-run summary wrong: '+s2);
   const s3=await p.evaluate(()=>jobSummary({status:'failed',key:'run',text:''}));if(!/did not finish/.test(s3))out.push('failed summary wrong');
   if(!(await p.locator('#jobbox .jobsum').innerText()).length)out.push('no summary line');
   await p.click('button:has-text("Erase everything")');await p.waitForSelector('input[placeholder^="type HARD RESET"]');
   const btn=await p.locator('button:has-text("Save a backup, then clear")').count();if(!btn)out.push('no confirm button');
   await p.fill('input[placeholder^="type HARD RESET"]','HARD RESET');await p.click('button:has-text("Save a backup, then clear")');
   await p.waitForTimeout(400);if(!(await p.locator('input[placeholder^="type HARD RESET"]').count()))out.push('a wrong phrase was accepted');
   await p.click('button:has-text("Cancel")');await p.waitForSelector('button:has-text("Erase everything")');
   await p.screenshot({path:'/tmp/v2-home-'+w+'.png'});
   await p.click(nav+' button:has-text("Advanced")');await p.waitForSelector('details.cmd');
   const n=await p.locator('details.cmd').count();if(n<15)out.push('Advanced lists only '+n);
   const body=await p.locator('main').innerText();for(const bad of ['send auto','Arm','reconsent','Resume'])if(body.includes(bad))out.push('Advanced shows '+bad);
   await p.click('details.cmd:has(summary:has-text("Delete old leads")) summary');await p.waitForSelector('input[placeholder="type PURGE"]');
   await p.screenshot({path:'/tmp/v2-advanced-'+w+'.png'});
  }
  await p.click(nav+' button:has-text("Replies")');await p.waitForSelector('h2:has-text("Replies")');await p.waitForTimeout(300);
  await p.screenshot({path:'/tmp/v2-replies-'+w+'.png'});
  for(const tab of ["Home","Replies","Advanced","Leads"]){await p.click(nav+' button:has-text("'+tab+'")');await p.waitForTimeout(300);
   const over=await p.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth);if(over>0)out.push('OVERFLOW '+w+' '+tab+' '+over)}
  if(w===360)await p.screenshot({path:'/tmp/v2-phone-'+w+'.png'});
  await p.close()}
 console.log(JSON.stringify({out,errs}));await b.close()})()
'''


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_home_replies_and_advanced_work_in_a_browser(ready, tmp_path, monkeypatch):
    cfg, store = ready
    root = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True).stdout.strip()
    if not root or not os.path.isdir(os.path.join(root, "playwright")):
        pytest.skip("playwright not installed")
    fake = tmp_path / "fake_runner.py"
    fake.write_text("import sys, time\nprint('ARGS', *sys.argv[1:], flush=True)\nif 'run' in sys.argv: time.sleep(30)\n")
    monkeypatch.setenv("LEADPROOF_JOB_RUNNER", json.dumps([sys.executable, str(fake)]))
    monkeypatch.setattr(resetops, "default_backup_dir", lambda: tmp_path / "backups")
    srv, state = panel.serve(cfg, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        (tmp_path / "ui.js").write_text(JS)
        r = subprocess.run(["node", str(tmp_path / "ui.js"), f"http://127.0.0.1:{srv.server_address[1]}/?token={state.token}"],
                           capture_output=True, text=True, env={**os.environ, "NODE_PATH": root}, timeout=240)
    finally:
        for p in list(state.jobs.procs.values()):
            p.kill()
        srv.shutdown()
    assert r.returncode == 0, r.stderr[-1500:]
    res = json.loads(r.stdout.strip().splitlines()[-1])
    assert not res["out"], res["out"]
    assert not res["errs"], res["errs"]
    assert store.db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] > 0          # the wrong phrase deleted nothing


def test_the_apps_script_and_static_builds_carry_no_run_screens():
    for f in (ROOT / "modes/google-apps-script/Panel.html", ROOT / "modes/github-pages/dist/index.html"):
        if not f.exists():
            continue
        t = f.read_text()
        for needle in ("/api/jobs", "/api/reset", "/api/commands", "viewHome", "viewRun", "Start fresh", "RUN-BEGIN"):
            assert needle not in t, f"{f.name} contains {needle}"

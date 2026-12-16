"""Responsive pass (0.7.1), run in a real Chromium against the live panel server: no sideways page scroll from 320 to 1300 px on every tab,
and on a phone the Filters sheet has a close button (X) that works, plus Escape, and focus returns to the Filters button."""
import os
import shutil
import subprocess
import threading

import pytest

from leadproof import panel
from test_send import ready  # noqa: F401  (fixture: leads, drafts)

JS = r'''
const {chromium}=require('playwright');
(async()=>{const url=process.argv[2];const out=[];const errs=[];const b=await chromium.launch();
 for(const w of [320,360,390,548,768,1024,1300]){
  const p=await b.newPage({viewport:{width:w,height:800}});p.on('pageerror',e=>errs.push(w+': '+String(e)));p.on('console',m=>{if(m.type()==='error')errs.push(w+': '+m.text())});
  await p.goto(url);await p.waitForSelector('h2:has-text("Home")');await p.click((w<960?'#bottom':'#tabs')+' button:has-text("Leads")');await p.waitForSelector('.lead');
  for(const tab of ["Home","Replies","Advanced","Leads","Approved","Compliance","Report","Send","About"]){
   await p.click((w<960?'#bottom':'#tabs')+' button:has-text("'+tab+'")');await p.waitForTimeout(250);
   const over=await p.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth);
   if(over>0)out.push('OVERFLOW '+w+' '+tab+' '+over)}
  await p.click((w<960?'#bottom':'#tabs')+' button:has-text("Leads")');await p.waitForSelector('.lead');
  if(w<640){
   await p.click('.fbtn');await p.waitForSelector('.fsheet[open] .xbtn');
   const box=await p.locator('.fsheet[open] .xbtn').boundingBox();
   if(!box||box.width<44||box.height<44)out.push('X too small '+w);
   if(w===390)await p.screenshot({path:'/tmp/sheet-390.png'});
   await p.click('.fsheet[open] .xbtn');
   if(await p.locator('.fsheet[open]').count())out.push('X did not close '+w);
   if(!(await p.evaluate(()=>document.activeElement.classList.contains('fbtn'))))out.push('focus not returned '+w);
   await p.click('.fbtn');await p.keyboard.press('Escape');
   if(await p.locator('.fsheet[open]').count())out.push('Escape did not close '+w);
   await p.selectOption('.statusel','evidenced');
   if(!(await p.locator('.statusel').isVisible()))out.push('status select hidden '+w);
   if(await p.locator('.chips').isVisible())out.push('chips shown on phone '+w);
  }else{ if(!(await p.locator('.chips').isVisible()))out.push('chips hidden '+w)}
  if(w===390||w===548||w===1300)await p.screenshot({path:'/tmp/leads-'+w+'.png',fullPage:false});
  await p.close()}
 console.log(JSON.stringify({out,errs}));await b.close()})()
'''


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_no_sideways_scroll_and_the_filter_sheet_closes(ready):
    cfg, store = ready
    root = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True).stdout.strip()
    if not root or not os.path.isdir(os.path.join(root, "playwright")):
        pytest.skip("playwright not installed")
    srv, state = panel.serve(cfg, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        open("/tmp/responsive.js", "w").write(JS)
        r = subprocess.run(["node", "/tmp/responsive.js", f"http://127.0.0.1:{srv.server_address[1]}/?token={state.token}"],
                           capture_output=True, text=True, env={**os.environ, "NODE_PATH": root}, timeout=240)
    finally:
        srv.shutdown()
    assert r.returncode == 0, r.stderr[-1500:]
    import json
    res = json.loads(r.stdout.strip().splitlines()[-1])
    assert res["out"] == [] and res["errs"] == [], res

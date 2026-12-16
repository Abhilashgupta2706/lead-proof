"""Bulk select on the Leads tab (0.7.3), in a real Chromium: only one kind of card can be ticked at a time, the bulk action needs a second
click that shows the count, and it marks every ticked prospect through the ordinary single-lead route. Nothing here sends."""
import json
import os
import shutil
import subprocess
import threading

import pytest

from leadproof import panel
from test_prospects import osm_run, by_name  # noqa: F401

JS = r'''
const {chromium}=require('playwright');
(async()=>{const url=process.argv[2];const out=[];const errs=[];const b=await chromium.launch();
 const p=await b.newPage({viewport:{width:1300,height:900}});p.on('pageerror',e=>errs.push(String(e)));p.on('console',m=>{if(m.type()==='error')errs.push(m.text())});
 await p.goto(url);await p.click('#tabs button:has-text("Leads")');await p.waitForSelector('.lead');
 const kinds=await p.$$eval('.bsel input',a=>a.map(x=>x.dataset.kind).sort().join(','));
 if(kinds!=='approve,use,use')out.push('kinds '+kinds);
 await p.locator('.bsel input[data-kind=use]').first().check();
 const dis=await p.$$eval('.bsel input[data-kind=approve]',a=>a.map(x=>x.disabled));
 if(!dis.length||dis.some(d=>!d))out.push('other kind not disabled');
 if(await p.locator('.bsel input[data-kind=use]:disabled').count())out.push('same kind disabled');
 await p.click('.bulkrow button:has-text("Tick all \\"Use anyway\\"")');
 if(await p.locator('.bsel input:checked').count()!==2)out.push('tick all use');
 const bar=await p.locator('.bulkbar').innerText();if(!/2 cards selected/.test(bar))out.push('bar '+bar);
 const btn=p.locator('.bulkbar button:has-text("Use anyway for 2")');await btn.click();
 const armed=await p.locator('.bulkbar button.confirm').innerText();if(!/Confirm: use anyway for 2/.test(armed))out.push('armed '+armed);
 await p.waitForTimeout(900);await p.locator('.bulkbar button.confirm').click();
 await p.waitForTimeout(1500);
 if(await p.locator('.bulkbar:visible').count())out.push('bar still visible');
 await p.setViewportSize({width:375,height:700});await p.locator('.bsel input').first().check();
 const over=await p.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth);if(over>0)out.push('overflow '+over);
 console.log(JSON.stringify({out,errs}));await b.close()})()
'''


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_bulk_select_one_kind_and_confirm(osm_run):
    cfg, store, _ = osm_run
    root = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True).stdout.strip()
    if not root or not os.path.isdir(os.path.join(root, "playwright")):
        pytest.skip("playwright not installed")
    leads = by_name(store)
    store.set_manual_use(leads["Quiet Clinic"]["id"], True, "panel")      # test setup: one card is 'approve' kind, two are 'use' kind
    srv, state = panel.serve(cfg, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        open("/tmp/bulk.js", "w").write(JS)
        r = subprocess.run(["node", "/tmp/bulk.js", f"http://127.0.0.1:{srv.server_address[1]}/?token={state.token}"],
                           capture_output=True, text=True, env={**os.environ, "NODE_PATH": root}, timeout=120)
    finally:
        srv.shutdown()
    assert r.returncode == 0, r.stderr[-1500:]
    res = json.loads(r.stdout.strip().splitlines()[-1])
    assert res["out"] == [] and res["errs"] == [], res
    from leadproof.db import Store
    s2 = Store(cfg.db_path)
    names = {l["company"] for l in s2.all_leads() if l["manual_use"]}
    assert names == {"Quiet Clinic", "Phone Only Clinic", "Social Clinic"}


JS2 = r'''
const {chromium}=require('playwright');
(async()=>{const url=process.argv[2];const out=[];const errs=[];const b=await chromium.launch();
 for(const w of [1300,375]){
 const p=await b.newPage({viewport:{width:w,height:900}});p.on('pageerror',e=>errs.push(String(e)));p.on('console',m=>{if(m.type()==='error')errs.push(m.text())});
 await p.goto(url);await p.click((w<960?'#bottom':'#tabs')+' button:has-text("Leads")');await p.waitForSelector('.lead');
 const nav=(w<960?'#bottom':'#tabs')+' button';
 if(/null/.test(await p.locator('.bulkrow').innerText()))out.push('null text '+w);
 const leadsNames=await p.$$eval('.lead h3',a=>a.map(x=>x.textContent));
 if(leadsNames.includes('Quiet Clinic'))out.push('approved lead still on Leads '+w);
 if(!/approved lead is in the Approved tab/.test(await p.locator('.page-h').innerText()))out.push('no pointer '+w);
 await p.click(nav+':has-text("Approved")');await p.waitForSelector('.page-h h2:has-text("Approved")');
 const an=await p.$$eval('.lead h3',a=>a.map(x=>x.textContent));
 if(an.join()!=='Quiet Clinic')out.push('approved tab '+an.join()+' '+w);
 if(await p.locator('.bsel').count())out.push('bulk box on approved '+w);
 if(!(await p.locator('.chip:has-text("Draft needs reading")').count()&&w>=640||w<640))out.push('chips '+w);
 const over=await p.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth);if(over>0)out.push('overflow '+w+' '+over);
 await p.close()}
 console.log(JSON.stringify({out,errs}));await b.close()})()
'''


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_approved_tab_holds_only_approved_leads(osm_run):
    cfg, store, _ = osm_run
    root = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True).stdout.strip()
    if not root or not os.path.isdir(os.path.join(root, "playwright")):
        pytest.skip("playwright not installed")
    q = by_name(store)["Quiet Clinic"]
    store.set_manual_use(q["id"], True, "panel")
    store.set_status(q["id"], "approved", "panel")
    srv, state = panel.serve(cfg, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        open("/tmp/appr.js", "w").write(JS2)
        r = subprocess.run(["node", "/tmp/appr.js", f"http://127.0.0.1:{srv.server_address[1]}/?token={state.token}"],
                           capture_output=True, text=True, env={**os.environ, "NODE_PATH": root}, timeout=120)
    finally:
        srv.shutdown()
    assert r.returncode == 0, r.stderr[-1500:]
    res = json.loads(r.stdout.strip().splitlines()[-1])
    assert res["out"] == [] and res["errs"] == [], res

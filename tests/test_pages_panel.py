"""Run the browser-side Sheets client (mode 3B panel) in Node against an in-memory fake of the Sheets API."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

SCRIPT = r"""
const fs=require('fs'),vm=require('vm');
const dist=process.argv[1];
const sheets={leads:[],evidence:[],optouts:[],meta:[]};
const LEAD=%s, EV=%s, OPT=%s;
const now='2026-12-11T00:00:00.000000Z';
const lead=(id,email,origin,extra={})=>Object.assign({id,email,email_origin:origin,domain:email.split('@')[1],company:'Co '+id.slice(0,3),status:'evidenced',score:40,reviewed:0,created_at:now,updated_at:now,country:''},extra);
const L=[lead('a'.repeat(32),'info@one.example','published'),lead('b'.repeat(32),'jane@two.example','published'),lead('c'.repeat(32),'=HYPERLINK(1)@x.example','guess')];
sheets.leads=[LEAD,...L.map(l=>LEAD.map(c=>l[c]===undefined?'':l[c]))];
sheets.evidence=[EV,...L.map((l,i)=>[ 'e'+i,l.id,'sig','Our website is slow and annoying','https://x.example/'+i,now,'h','1','public-pages'])];
sheets.optouts=[OPT];
sheets.meta=[['key','value'],['last_success',new Date().toISOString().replace('Z','000Z')]];
const log=[];
async function fakeFetch(url,opts={}){
  const u=new URL(url);const m=/\/spreadsheets\/SID(.*)$/.exec(u.pathname+u.search.replace(/\?.*/,''));
  const path=u.pathname.replace('/v4/spreadsheets/SID','');
  const body=opts.body?JSON.parse(opts.body):null;log.push([opts.method||'GET',path,u.search]);
  if(opts.headers.Authorization!=='Bearer tok')return {status:401,ok:false,json:async()=>({})};
  let out={};
  if((opts.method||'GET')==='GET'){const tab=path.split('/values/')[1];out={values:sheets[tab]};}
  else if(path.endsWith(':batchUpdate')){for(const d of body.data){const [tab,cell]=d.range.split('!');const col=cell.replace(/\d+/,'');const row=+cell.replace(/\D+/,'');
     let ci=0;for(const ch of col)ci=ci*26+ch.charCodeAt(0)-64;ci--;if(typeof d.values[0][0]==='string'&&/^[=+\-@]/.test(d.values[0][0]))throw new Error('formula written');sheets[tab][row-1][ci]=d.values[0][0];}}
  else if(path.includes(':append')){const tab=path.split('/values/')[1].split('!')[0];sheets[tab].push(...body.values);}
  return {status:200,ok:true,json:async()=>out};
}
const ctx={console,Date,TextEncoder,fetch:fakeFetch,URL};ctx.window=ctx;vm.createContext(ctx);
for(const f of ['sha256.js','lib.js','sheets-route.js'])vm.runInContext(fs.readFileSync(dist+'/'+f,'utf8'),ctx);
(async()=>{
  const R=ctx.LPRoute;ctx.LPConnect('tok','SID',{packs:'strict',personal_email:'review',retention_days:90,default_country:'',allow_terms_violating_sources:'false'});
  const res={};
  const leads=await R('/api/leads','GET',{});res.gate=Object.fromEntries(leads.map(l=>[l.id[0],l.gate.passed]));
  res.reasons=Object.fromEntries(leads.map(l=>[l.id[0],l.gate.reasons.map(r=>r.rule)]));
  try{await R('/api/lead/'+'b'.repeat(8)+'/approve','POST',{});res.approveJane='ok'}catch(e){res.approveJane=e.message}
  try{await R('/api/lead/'+'c'.repeat(8)+'/approve','POST',{});res.approveGuess='ok'}catch(e){res.approveGuess=e.message}
  await R('/api/lead/'+'a'.repeat(8)+'/approve','POST',{});
  await R('/api/optout','POST',{kind:'domain',value:'one.example'});
  res.status=Object.fromEntries(sheets.leads.slice(1).map(r=>[r[0][0],r[LEAD.indexOf('status')]]));
  res.reviewedJane=sheets.leads[2][LEAD.indexOf('reviewed')];
  res.optouts=sheets.optouts.length-1;res.optKey=sheets.optouts[1][0];
  res.report=await R('/api/report','GET',{});
  try{ctx.LPConnect('bad','SID');await R('/api/optouts','GET',{});res.expired='no error'}catch(e){res.expired=e.message}
  console.log(JSON.stringify(res));
})().catch(e=>{console.error(e);process.exit(1)});
"""


def test_pages_panel_data_layer():
    from leadproof.exchange import EVID_COLS, LEAD_COLS, OPT_COLS
    from leadproof.db import optout_key
    subprocess.run([sys.executable, str(ROOT / "modes/github-pages/build.py")], check=True, capture_output=True)
    code = SCRIPT % (json.dumps(LEAD_COLS), json.dumps(EVID_COLS), json.dumps(OPT_COLS))
    r = subprocess.run(["node", "-e", code, str(ROOT / "modes/github-pages/dist")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["gate"] == {"a": True, "b": False, "c": False}
    assert out["reasons"]["b"] == ["personal_email"] and "guessed_email" in out["reasons"]["c"]
    assert out["approveJane"] == "ok" and out["status"]["b"] == "approved"      # a human review unlocks a personal address
    assert "gate still blocks" in out["approveGuess"] and "guessed_email" in out["approveGuess"]   # but never a guessed one
    assert out["reviewedJane"] == "1"
    assert out["status"]["a"] == "suppressed"                           # opt-out applied after approval
    assert out["optouts"] == 1 and out["optKey"] == optout_key("domain", "one.example")   # same hash as Python
    assert out["report"]["stale"] is False and out["report"]["optouts"] == 1
    assert "expired" in out["expired"]

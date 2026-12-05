#!/usr/bin/env python3
"""Build public/demo/index.html: the real UI (webui.html) plus a shim that fakes the /api backend with SAMPLE data.

The result is a static, clearly-labelled DEMO for hosting (e.g. Vercel). It contains no real data and cannot
reach a real Jhacvis. Rebuild after editing webui.html:  .venv/bin/python make_demo.py
"""
from pathlib import Path

HOME = Path(__file__).parent

SHIM = r"""<script>
/* ===== DEMO SHIM: fakes the Jhacvis backend with sample data. Nothing here is real. ===== */
(()=>{
window.__DEMO=1;
const realFetch=window.fetch.bind(window);
const subs=new Set();let approvalResolve=null,aid=0;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const emit=ev=>subs.forEach(s=>s._send(ev));
const j=o=>new Response(JSON.stringify(o),{headers:{'Content-Type':'application/json'}});
let cpu=24,mem=61,spPlaying=true,spPos=62000,spDur=213000;
const STATE={
  briefs:[
    {name:'2026-12-05',text:'**Saturday: sample brief**\n\n**Calendar**\n- 10:00 Design review with the product team\n- 14:30 Customer call (prep note ready)\n\n**Inbox**\n- 3 messages need a reply; none urgent\n\n**Top 3 for today**\n1. Finish the Q3 report draft\n2. Reply to the supplier quote\n3. Book flights for the offsite'},
    {name:'2026-12-04-wrap',text:'**Wrap-up**\n- Shipped the release notes\n- Followed up with two partners\n- Moved the planning session to Monday'}],
  memory:['[Prefers short answers](prefers-short-answers.md) - lead with the answer, detail only if asked','[Weekly planning](weekly-planning.md) - planning session is Monday 09:30','[Travel](travel.md) - aisle seat, no red-eyes'],
  stale:[],
  audit:[['10:41:02','mcp__claude_ai_Google_Calendar__list_events','READ','auto-allow'],['10:41:01','mcp__claude_ai_Google_Calendar__list_calendars','READ','auto-allow'],['09:12:44','mcp__claude_ai_Slack__slack_search_public','READ','auto-allow'],['09:12:40','mcp__claude_ai_Gmail__search_threads','READ','auto-allow'],['09:03:10','mcp__claude_ai_Gmail__create_draft','DRAFT','user-allow']].map(([t,tool,tier,decision])=>({t:'2026-12-05T'+t,who:'demo',tool,tier,decision,input:'{}'})),
  services:[{name:'Gmail',calls:14,last:'10:41',ok:true},{name:'Slack',calls:9,last:'09:12',ok:true},{name:'Google Calendar',calls:6,last:'10:41',ok:true},{name:'Atlassian',calls:3,last:'08:30',ok:true}]};
function sys(){cpu=Math.max(8,Math.min(60,cpu+(Math.random()-.5)*8));mem=Math.max(50,Math.min(75,mem+(Math.random()-.5)*2));
  return{cpu:+cpu.toFixed(1),mem:+mem.toFixed(1),disk:48.2,batt:87,procs:[],voice:'Demo voice',uptime:3600,jobs:4,mic:':2',host_uptime:3*86400+7200}}
async function ask(text){
  emit({type:'user',text});emit({type:'busy'});await sleep(500);
  const t=text.toLowerCase();
  const tool=n=>emit({type:'tool',name:n,tier:'READ',t:new Date().toLocaleTimeString([],{hour12:false})});
  if(/send|email|reply|draft|message/.test(t)){
    tool('search threads');await sleep(700);
    const id='d'+(++aid);
    emit({type:'approval',id,tool:'mcp__demo__send_message',tier:'OUTWARD',name:'send message',preview:JSON.stringify({to:'sample@example.com',subject:'Re: Supplier quote',body:'Thanks, we accept the revised quote.'},null,1)});
    const ok=await new Promise(r=>approvalResolve=r);emit({type:'approval_done',id});
    emit({type:'assistant',text:ok?'**Demo only:** nothing was actually sent. In the real app, outward actions always wait for your approval like this.':'Understood. I did not send anything.'});
  }else if(/calendar|meeting|schedule/.test(t)){
    tool('list calendars');await sleep(500);tool('list events');await sleep(700);
    emit({type:'assistant',text:'You have **two events** today (sample data):\n- 10:00 Design review with the product team\n- 14:30 Customer call, prep note ready\n\nThe rest of the day is open.'});
  }else if(/brief|urgent|today|wrap/.test(t)){
    tool('search threads');await sleep(500);tool('slack search public');await sleep(600);
    emit({type:'assistant',text:'**Quiet day** (sample data).\n- 3 messages need a reply, none urgent\n- Nothing is blocked in your tracker\n\n**Top 3**\n1. Finish the Q3 report draft\n2. Reply to the supplier quote\n3. Book flights for the offsite'});
  }else{
    await sleep(700);
    emit({type:'assistant',text:'This is the **Jhacvis demo**: the real interface running on sample data, with no assistant behind it. Try "what is on my calendar", "brief me", or "send a reply" to see approvals.'});
  }
  emit({type:'done'})}
window.fetch=(url,opts={})=>{const u=String(url);if(!u.startsWith('/api/'))return realFetch(url,opts);
  const body=opts.body?JSON.parse(opts.body):{};
  if(u==='/api/state')return Promise.resolve(j(STATE));
  if(u==='/api/spotify'){if(spPlaying)spPos=Math.min(spDur,spPos+5000);return Promise.resolve(j({configured:true,connected:true,playback:{playing:spPlaying,track:'Sample Song',artists:'Demo Artist',album:'Demo Album',art:null,progress_ms:spPos,duration_ms:spDur,device:{id:'demo1',name:'iPhone (demo)',type:'Smartphone',volume:40,supports_volume:true}}}))}
  if(u.startsWith('/api/spotify/search'))return Promise.resolve(j({ok:true,results:[{name:'Sample Song',by:'Demo Artist',uri:'spotify:track:'+'a'.repeat(22),kind:'track'},{name:'Another Tune',by:'Demo Band',uri:'spotify:track:'+'b'.repeat(22),kind:'track'},{name:'Third Track',by:'Demo Duo',uri:'spotify:track:'+'c'.repeat(22),kind:'track'}]}));
  if(u==='/api/spotify/token'||u==='/api/spotify/web-device')return Promise.resolve(j({ok:false,error:'Demo only'}));
  if(u==='/api/spotify/devices')return Promise.resolve(j({devices:[{id:'demo1',name:'iPhone (demo)',type:'Smartphone',active:true,volume:40},{id:'demo2',name:'MacBook (demo)',type:'Computer',active:false,volume:50}]}));
  if(u==='/api/spotify/control'){if(body.action==='play')spPlaying=true;if(body.action==='pause')spPlaying=false;if(body.action==='next'||body.action==='previous')spPos=0;return Promise.resolve(j({ok:true}))}
  if(u.startsWith('/api/route'))return Promise.resolve(j({ok:true,distance_m:3100,duration_s:391,destination:{name:'Sample destination (demo)',lat:40.78,lon:-73.97},waze:'https://waze.com/ul?q=Demo&navigate=yes',steps:[{text:'Head out on 7th Avenue',distance_m:49,lat:40.75,lon:-73.98},{text:'Turn right onto West 43rd Street',distance_m:274,lat:40.76,lon:-73.99},{text:'Turn right onto 8th Avenue',distance_m:1247,lat:40.76,lon:-73.99},{text:'Continue straight onto Central Park West',distance_m:442,lat:40.77,lon:-73.97},{text:'Arrive at your destination',distance_m:0,lat:40.78,lon:-73.97}]}));
  if(u==='/api/sys')return Promise.resolve(j(sys()));
  if(u==='/api/me')return Promise.resolve(j({login:'demo visitor',role:'admin',remote:false}));
  if(u==='/api/devices')return Promise.resolve(j({devices:[]}));
  if(u==='/api/ask'){ask(String(body.text||''));return Promise.resolve(j({ok:true}))}
  if(u==='/api/approve'){if(approvalResolve){approvalResolve(body.decision!=='deny');approvalResolve=null}return Promise.resolve(j({ok:true}))}
  if(u==='/api/stop'){emit({type:'error',text:'Demo: emergency stop would cancel the running task here.'});return Promise.resolve(j({ok:true}))}
  if(u==='/api/listen'){emit({type:'error',text:'Demo: voice input needs the real Jhacvis running on your Mac.'});return Promise.resolve(j({ok:true}))}
  return Promise.resolve(j({ok:true}))};
window.EventSource=class{constructor(){subs.add(this);setTimeout(()=>{this.onopen&&this.onopen();
    this._send({type:'history',items:[{type:'assistant',text:'Welcome to the **Jhacvis demo**. Everything here is sample data and nothing is connected to a real account.'}],pending:[]})},60)}
  _send(ev){this.onmessage&&this.onmessage({data:JSON.stringify(ev)})}close(){subs.delete(this)}};
document.addEventListener('DOMContentLoaded',()=>{const b=document.createElement('div');b.textContent='DEMO · SAMPLE DATA · NOT CONNECTED';
  b.style.cssText='position:fixed;top:0;left:50%;transform:translateX(-50%);z-index:50;white-space:nowrap;max-width:100vw;overflow:hidden;font:700 9px ui-monospace,Menlo,monospace;letter-spacing:.14em;background:#ffb13d;color:#1a1000;padding:2px 12px;border-radius:0 0 8px 8px;pointer-events:none';
  document.body.append(b);document.title='Jhacvis (demo)';
  const st=document.createElement('style');st.textContent='@media(max-width:950px){#app{padding-top:max(24px,calc(env(safe-area-inset-top) + 16px))!important}}';document.head.append(st)});
})();
</script>
"""


def main() -> None:
    html = (HOME / "webui.html").read_text()
    i = html.rindex("<script>")  # the main script is the last one; the shim must come right before it
    out = html[:i] + SHIM + html[i:]
    (HOME / "public" / "demo").mkdir(parents=True, exist_ok=True)
    (HOME / "public" / "demo" / "index.html").write_text(out)
    print(f"wrote public/demo/index.html ({len(out)} bytes)")


if __name__ == "__main__":
    main()

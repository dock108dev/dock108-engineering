"""Static assets for the portable local report."""

REGISTRY = {
    "schema_version": 1,
    "hooks": [
        {
            "id": "slow-tests",
            "name": "Test loops",
            "purpose": "Flag expensive repeated testing while preserving necessary verification.",
        },
        {
            "id": "monitoring",
            "name": "Long monitoring",
            "purpose": "Ask what another observation window will establish.",
            "runs_with": "slow-tests",
        },
        {
            "id": "launcher-tests",
            "name": "Tests inside scripts",
            "purpose": "Check for long child tests at Bash callbacks.",
            "runs_with": "slow-tests",
            "standalone_retired": True,
        },
        {
            "id": "handoff-review",
            "name": "Engineering handoffs",
            "purpose": "Challenge unsupported blockers and keep authorized work moving.",
            "retired": True,
        },
        {
            "id": "early-review",
            "name": "Early gates and long runs",
            "purpose": "Question proposed gates and long runs, then observe subsequent actions without claiming causal savings.",
            "retired": True,
        },
        {
            "id": "hook-review",
            "name": "Shared logging",
            "purpose": "Record collection failures, replay deferred events, and keep the dashboard current.",
            "system_component": True,
        },
        {
            "id": "learning-timeline",
            "name": "Learning timeline",
            "purpose": "Connect agent-reported findings with observed changes, check results and remaining work.",
            "system_component": True,
            "retired": True,
        },
    ],
}

CSS = r"""*{box-sizing:border-box}body{background:#f4f6f8;color:#172538;font:15px/1.48 system-ui,sans-serif;margin:0;font-variant-numeric:tabular-nums}
main{max-width:1100px;margin:42px auto;padding:0 26px}header,.heading,.metrics,.controls{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px}
header{margin-bottom:22px}.label{font-size:11px;font-weight:720;letter-spacing:1.6px;color:#176256}h1,h2,h3,p{margin:0}h1{font-size:34px;letter-spacing:-1px}h2{font-size:19px;letter-spacing:-.4px}h3{margin:20px 0 6px;font-size:16px}
p,.time,small,footer{color:#526277;font-size:13px}p{margin:5px 0 12px}small{display:block;overflow-wrap:anywhere}.time{text-align:right}a{color:#07695e;text-underline-offset:3px;font-size:14px}
.live{background:#12373c;color:#fff;border:none}.live p{color:#b9d9d8;margin-bottom:0}.metrics{justify-content:flex-start;gap:6%;margin:12px 0;color:#cae7e3}
.metrics b{color:#8ce6ca;margin-right:6px;font-size:25px}.heading{margin-top:26px}
.tiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:14px 0}
article,section,details{background:#fff;border:1px solid #dce2e8;border-radius:14px;padding:20px 22px}article{padding:16px;color:#405064;font-size:14px}strong{display:block;font-size:28px;color:#142737;margin:3px 0}
.notice{padding:9px 13px;border-left:3px solid #b67920;background:#fff4df;color:#774404;margin:10px 0}
.scroll{overflow:auto}table{font-size:14px;border-collapse:collapse;width:100%}th,td{text-align:left;padding:11px 10px;border-bottom:1px solid #e6ebee;vertical-align:top}
th{color:#627183;font-size:12px;font-weight:600;background:#f6f8fa}td:first-child{white-space:nowrap}td:last-child{overflow-wrap:anywhere}tr:last-child td{border:none}tr:hover{background:#f4faf8}
details{margin-top:12px;padding:16px 22px}summary{cursor:pointer;font-weight:600}details[open] summary{margin-bottom:14px}.controls{justify-content:flex-start;margin:14px 0;font-size:13px}
input,select{max-width:100%;background:white;padding:8px;border-radius:6px;border:1px solid #b0bcca;font:inherit;color:inherit}footer{margin:20px 0}
@media(max-width:760px){main{padding:0 13px;margin:18px auto}header{display:block}.time{text-align:left;margin-top:6px}.tiles{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}article,section,details{padding:13px}.metrics{gap:14px}.metrics b{font-size:21px;display:block}td,th{padding:9px 7px}table{min-width:580px}.controls>*{width:100%}h1{font-size:28px}}
@media(max-width:760px){
 section .scroll table,section tbody{display:block;min-width:0}
 section thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
 section tr{display:grid;grid-template-columns:auto 1fr;gap:3px 10px;padding:12px 0;border-top:1px solid #dde5eb}
 section td{padding:0;border:0;overflow-wrap:anywhere}
 section td:nth-child(1),section td:nth-child(2){font-size:12px;color:#526277}
 section td:nth-child(2){text-align:right}
 section td:nth-child(n+3){grid-column:1/-1}
 section td:nth-child(3){font-weight:650}
 section td:nth-child(4)::before{content:'Trigger  ';color:#526277}
 section td:nth-child(5)::before{content:'Result  ';color:#526277}
}
"""

JS = r"""const [hook,kind,search]=['hook','kind','search'].map(id=>document.getElementById(id));
const rows=[...document.querySelectorAll('#events tr')];
function filter(){
  const term=search.value.toLowerCase().trim();
  let count=0;
  for(const row of rows){
    row.hidden=!!((hook.value && row.dataset.hook!==hook.value) ||
      (kind.value && row.dataset.kind!==kind.value) || !row.textContent.toLowerCase().includes(term));
    if(!row.hidden) count++;
  }
  document.getElementById('count').textContent=count+' matches';
}
for(const control of [hook,kind,search]) control.addEventListener('input',filter);
filter();
setInterval(()=>{
  if(!document.hidden && !document.querySelector('details[open]') && !window.scrollY && !window.getSelection().toString()) location.reload();
},60000);
"""

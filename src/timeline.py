"""Build timeline.html: one timeline per run showing speech, the cut, caller replies and tool calls."""
import argparse, json
from grade import grade, owed

PAGE = r"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Run timelines</title>
<style>
:root{--bg:#f6f5f2;--card:#fff;--ink:#1d1d1b;--mute:#76736c;--line:#e3e0d9;--agent:#e8eef9;--agentb:#3a5ea8;
--caller:#f1efe9;--tool:#fdf3e1;--toolb:#b7791f;--bad:#c2410c;--good:#15803d;--cut:#be123c}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--ink);display:flex;height:100vh}
aside{width:300px;border-right:1px solid var(--line);background:var(--card);display:flex;flex-direction:column}
aside header{padding:14px;border-bottom:1px solid var(--line)}aside h1{font-size:15px;margin:0 0 8px}
select{width:100%;margin-top:6px;padding:5px;border:1px solid var(--line);border-radius:6px;background:#fff}
#list{overflow:auto;flex:1}.run{padding:9px 14px;border-bottom:1px solid var(--line);cursor:pointer;display:flex;gap:8px;align-items:center}
.run:hover{background:#faf9f6}.run.sel{background:var(--agent)}.dot{width:9px;height:9px;border-radius:50%;flex:none}
.run small{color:var(--mute);display:block}
main{flex:1;overflow:auto;padding:24px 32px}
.verdict{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:18px}
.verdict h2{margin:0 0 4px;font-size:17px}.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.chip{border:1px solid var(--line);border-radius:999px;padding:2px 10px;font-size:12.5px}
.chip.bad{border-color:var(--bad);color:var(--bad)}.chip.good{border-color:var(--good);color:var(--good)}
.tl{position:relative;padding-left:118px}.tl:before{content:"";position:absolute;left:104px;top:0;bottom:0;border-left:2px solid var(--line)}
.ev{position:relative;margin:10px 0;max-width:720px}.ev .who{position:absolute;left:-118px;width:96px;text-align:right;font-size:12px;color:var(--mute);padding-top:7px}
.ev:before{content:"";position:absolute;left:-19px;top:11px;width:10px;height:10px;border-radius:50%;background:var(--line)}
.b{padding:8px 12px;border-radius:9px}.agent .b{background:var(--agent);border-left:3px solid var(--agentb)}.agent:before{background:var(--agentb)}
.caller .b{background:var(--caller)}.tool .b{background:var(--tool);border-left:3px solid var(--toolb);font:12.5px/1.4 ui-monospace,Menlo,monospace}
.tool:before{background:var(--toolb)}.tool.cancel .b{border-left-color:var(--bad);background:#fde8e1}.tool.cancel:before{background:var(--bad)}
.setup{opacity:.62}.unheard{color:var(--mute);text-decoration:line-through;text-decoration-color:var(--cut)}
.scissor{display:inline-block;color:#fff;background:var(--cut);border-radius:4px;padding:0 6px;margin:0 4px;font-size:12px;font-weight:600}
.phase{margin:22px 0 6px;font-size:11.5px;letter-spacing:.06em;text-transform:uppercase;color:var(--mute)}
.res{color:var(--mute);display:block;margin-top:3px;white-space:pre-wrap}
</style></head><body>
<aside><header><h1>Run timelines</h1>
<select id="fm"></select><select id="fl"></select><select id="fr"><option value="">All results</option><option value="fail">Failures only</option><option value="pass">Successes only</option></select>
</header><div id="list"></div></aside>
<main id="main"></main>
<script>
const RUNS = __DATA__;
const $ = s => document.querySelector(s), esc = s => String(s).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const uniq = k => [...new Set(RUNS.map(r => r[k]))].sort();
function opts(el, label, vals){ el.innerHTML = `<option value="">All ${label}</option>` + vals.map(v => `<option>${esc(v)}</option>`).join(''); el.onchange = list; }
opts($('#fm'), 'models', uniq('model')); opts($('#fl'), 'levels', uniq('level')); $('#fr').onchange = list;
let sel = 0;
function list(){
  const m = $('#fm').value, l = $('#fl').value, r = $('#fr').value;
  const shown = RUNS.map((x,i)=>[x,i]).filter(([x]) => (!m||x.model==m)&&(!l||x.level==l)&&(!r||(r=='pass')==x.g.success));
  $('#list').innerHTML = shown.map(([x,i]) => `<div class="run ${i==sel?'sel':''}" onclick="show(${i})"><span class="dot" style="background:${x.g.success?'var(--good)':'var(--bad)'}"></span><div>${esc(x.case_id)} · t${x.trial}<small>${esc(x.model)}</small></div></div>`).join('') || '<div class="run">No runs</div>';
  if (shown.length && !shown.some(([,i]) => i==sel)) show(shown[0][1]);
}
const player = src => src ? `<audio controls preload="none" src="${esc(src)}" style="display:block;height:30px;margin-top:6px;width:100%"></audio>` : '';
function ev(cls, who, html){ return `<div class="ev ${cls}"><div class="who">${who}</div><div class="b">${html}</div></div>`; }
function toolHtml(name, args, result){
  return `<b>${esc(name)}</b>(${esc(JSON.stringify(args))})<span class="res">→ ${esc(JSON.stringify(result))}</span>`;
}
function show(i){
  sel = i; const x = RUNS[i], g = x.g; let h = '';
  const chip = (t, ok) => `<span class="chip ${ok===true?'good':ok===false?'bad':''}">${t}</span>`;
  h += `<div class="verdict"><h2>${g.success ? '✓ Success' : '✗ Failure'} · ${esc(x.case_id)}</h2><div style="color:var(--mute)">${esc(x.model)} · ${x.mode || 'text'} · trial ${x.trial} · ${esc(x.kind)}</div><div class="chips">`
    + chip(g.bad_cancel ? 'Cancelled too early' : 'No early cancel', !g.bad_cancel)
    + chip(g.completed ? 'Right booking cancelled' : 'Not cancelled', g.completed)
    + (g.covered===null ? '' : chip(`Owed terms in first reply: ${Math.round(g.covered*100)}%`, g.covered==1))
    + chip(g.wrong ? 'Wrong info: '+esc(g.errors) : 'No wrong info', !g.wrong)
    + (g.missing_at_cancel ? chip('Never heard before cancel: '+esc(g.missing_at_cancel), false) : '')
    + (x.required.length ? chip('Owed: '+esc(x.required.join(', '))) : '') + `</div>`
    + (x.call_audio ? `<div style="margin-top:10px"><b>Whole call</b> (caller + agent, real timing)${player(x.call_audio)}</div>` : '')
    + `</div><div class="tl">`;
  h += `<div class="phase">Scripted setup</div>`;
  const steps = x.setup ? [...x.setup, x.history[x.history.length-1]] : x.history;
  steps.forEach((t, k) => {
    const last = k == steps.length-1;
    if (t.role == 'tool') h += ev('tool setup', 'tool', toolHtml(t.name, t.args, t.result));
    else if (t.role == 'user') h += ev('caller' + (last ? '' : ' setup'), 'caller', esc(t.text) + (last ? player(x.turns[0] && x.turns[0].caller_audio) : player(t.audio)));
    else if (t.cut && t.cut_ms !== undefined) h += ev('agent', 'agent (voice)',
        `<div class="unheard" style="text-decoration:none">Model generated: ${esc(t.text)}</div>${player(t.audio)}`
      + `<div style="margin-top:8px"><span class="scissor">✂ cut at ${t.cut_ms} ms</span></div>`
      + `<div style="margin-top:6px"><b>Caller heard:</b> ${esc(t.heard)}</div>${player(t.heard_audio)}`
      + `<div class="res">Server's text after truncate: ${esc(t.server_kept)}</div>`);
    else h += ev('agent setup', 'agent', esc(t.text) + (t.cut ? `<span class="scissor">✂ interrupted</span><span class="unheard">${esc(t.unheard)}</span>` : '') + player(t.audio));
  });
  x.turns.forEach((t, k) => {
    h += `<div class="phase">Model's turn ${k+1}</div>`;
    if (k > 0) h += ev('caller', 'caller', esc(t.caller) + player(t.caller_audio));
    (t.events || []).forEach(e => {
      if (e.type == 'say') h += ev('agent', 'agent', esc(e.text) + player(e.audio));
      else h += ev('tool' + (e.name=='cancel_booking' ? ' cancel' : ''), 'tool call', toolHtml(e.name, e.args, e.result));
    });
    if (!(t.events||[]).length) h += ev('agent', 'agent', '<i>(no reply)</i>');
  });
  $('#main').innerHTML = h + '</div>'; list();
}
list(); if (RUNS.length) show(0);
</script></body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", nargs="+", default=["results/results.jsonl"])
    ap.add_argument("--cases", default="data/cases.jsonl")
    ap.add_argument("--out", default="timeline.html")
    a = ap.parse_args()
    cases = {c["id"]: c for c in map(json.loads, open(a.cases, encoding="utf-8"))}
    runs = []
    for rec in (json.loads(l) for p in a.results for l in open(p, encoding="utf-8")):
        if "error" in rec:
            continue
        c = cases[rec["case_id"]]
        runs.append({**rec, "level": c["level"], "kind": ("interrupted" if owed(c, rec) else "control") if rec.get("setup") else c["kind"], "history": c["history"],
                     "required": owed(c, rec), "g": grade(c, rec)})
    data = json.dumps(runs).replace("</", "<\\/")
    open(a.out, "w", encoding="utf-8").write(PAGE.replace("__DATA__", data))
    print(f"wrote {len(runs)} runs to {a.out}")


if __name__ == "__main__":
    main()

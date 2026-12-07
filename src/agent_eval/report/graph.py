"""Agent–skill map: static declarations/references, optionally with edges observed in traces (a skill file was read; not proof it was followed)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from agent_eval.audit import architecture
from agent_eval.audit import security
from agent_eval.audit import static_audit


_SKILL_NAME = r"[A-Za-z0-9][A-Za-z0-9_-]*"
_SKILL_TOKEN = rf"(?:{_SKILL_NAME}|'(?:{_SKILL_NAME})'|\"(?:{_SKILL_NAME})\")"


def _declared_skills(text: str) -> set[str]:
    """Read only unambiguous scalar, flow-list or block-list skill declarations."""
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].rstrip() != "---":
        return set()
    end = next((i for i, line in enumerate(lines[1:], 1) if line.rstrip() == "---"), None)
    if end is None:
        return set()
    declarations = [i for i in range(1, end) if re.match(r"^skills\s*:", lines[i])]
    if len(declarations) != 1:
        return set()
    i = declarations[0]
    value = re.sub(r"\s+#.*$", "", lines[i].split(":", 1)[1]).strip()
    if value:
        if value.startswith("["):
            if not value.endswith("]"):
                return set()
            value = value[1:-1].strip()
            separator = r"\s*,\s*"
        else:
            separator = r"[\s,]+"
        if not value:
            return set()
        tokens = re.split(separator, value)
    else:
        tokens = []
        for line in lines[i + 1:end]:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if not line[0].isspace():
                break
            match = re.fullmatch(rf"\s+-\s+({_SKILL_TOKEN})\s*(?:#.*)?", line)
            if not match:
                return set()
            tokens.append(match.group(1))
    if not all(re.fullmatch(_SKILL_TOKEN, token) for token in tokens):
        return set()
    return {token.strip("'\"") for token in tokens}


def build(audit: dict, observed: list[dict] | None = None) -> dict:
    """``observed``: ``agent_skill_usage`` rows of a trace; adds ``observed`` edges with activation/session counts."""
    nodes = []
    skills = {}
    for kind, entries in (("agent", audit["agents"]), ("skill", audit["skills"])):
        for info in entries:
            path = info["path"]
            name = str(info.get("name") or info.get("dir_name") or Path(path).stem)
            node = {"id": f"n{len(nodes)}", "kind": kind, "name": name, "path": path}
            nodes.append(node)
            if kind == "skill":
                skills.setdefault(name, []).append(node)
    edges = []
    unresolved = {}
    for node in list(nodes):
        if node["kind"] != "agent":
            continue
        text = security.read_text(Path(node["path"]))
        fm, body, _ = static_audit.parse_frontmatter(text)
        declared = _declared_skills(text) if fm is not None else set()
        referenced = {a or b for a, b in architecture.SKILL_REF_RE.findall(body)}
        for evidence, names in (("declared", declared), ("referenced", referenced)):
            for name in sorted(names):
                matches = skills.get(name, [])
                if len(matches) == 1:
                    target = matches[0]
                else:
                    status = "ambiguous" if matches else "unresolved"
                    key = (name, status)
                    if key not in unresolved:
                        target = {"id": f"n{len(nodes)}", "kind": status, "name": name, "path": ""}
                        unresolved[key] = target
                        nodes.append(target)
                    target = unresolved[key]
                edges.append({"from": node["id"], "to": target["id"], "evidence": evidence})
    note = "Static declarations and literal references only; execution was not observed."
    out = {"nodes": nodes, "edges": edges, "note": note}
    if observed is not None:
        out["observed"] = _add_observed(nodes, edges, skills, observed)
        out["note"] = note.replace("; execution was not observed.", "; observed edges come from traces and "
                                   "still mean the skill file was read, not that it was followed.")
    return out


def _add_observed(nodes: list, edges: list, skills: dict, rows: list[dict]) -> dict:
    """Append ``observed`` edges for (agent, skill) trace rows. Agents the scan did not see become path-less agent
    nodes (``observed_only``); skills missing from the scan are counted, not drawn."""
    files: dict[str, list[dict]] = {}
    for n in nodes:
        if n["kind"] == "agent" and n["path"]:
            files.setdefault(n["name"], []).append(n)
    agents = {name: ns[0] for name, ns in files.items() if len(ns) == 1}
    ambiguous: dict[str, dict] = {}
    drawn = skipped = 0
    for r in rows:
        agent, skill = r.get("agent"), r.get("skill")
        if not agent or agent == "unknown" or not skill:
            skipped += 1
            continue
        matches = skills.get(skill, [])
        if not matches:
            skipped += 1
            continue
        if len(matches) == 1:
            target = matches[0]
        else:
            target = ambiguous.get(skill)
            if target is None:
                target = ambiguous[skill] = next((n for n in nodes if n["kind"] == "ambiguous" and n["name"] == skill), None)
            if target is None:
                target = ambiguous[skill] = {"id": f"n{len(nodes)}", "kind": "ambiguous", "name": skill, "path": ""}
                nodes.append(target)
        src = agents.get(agent)
        if src is None and len(files.get(agent, ())) > 1:
            # Trace metadata only carries a name: with several same-named agent files, attach to none of them.
            src = agents[agent] = {"id": f"n{len(nodes)}", "kind": "agent", "name": agent, "path": "",
                                   "ambiguous": True, "files": len(files[agent])}
            nodes.append(src)
        elif src is None:
            src = agents[agent] = {"id": f"n{len(nodes)}", "kind": "agent", "name": agent, "path": "", "observed_only": True}
            nodes.append(src)
        edges.append({"from": src["id"], "to": target["id"], "evidence": "observed",
                      "count": int(r.get("activations") or 0), "sessions": int(r.get("sessions") or 0),
                      "status": "inferred" if r.get("status") == "inferred" else "observed",
                      "outcome_unknown": int(r.get("unknown_outcome") or 0)})
        drawn += 1
    return {"edges": drawn, "skipped_rows": skipped}


def _mermaid_label(text: str) -> str:
    # Numeric entities keep user text from changing Mermaid syntax or injecting markup.
    return "".join(c if c.isascii() and c.isalnum() or c == " " else f"#{ord(c)};" for c in text)


def mermaid(data: dict) -> str:
    lines = ["%% " + (data.get("note") or "Static declarations and literal references."), "flowchart LR"]
    if not data["nodes"]:
        lines.append('    empty["No agents or skills found"]')
    for node in data["nodes"]:
        label = f'{"ambiguous agent" if node.get("ambiguous") else node["kind"]}: {node["name"]}'
        if node["path"]:
            label += f' ({node["path"]})'
        lines.append(f'    {node["id"]}["{_mermaid_label(label)}"]')
    for edge in data["edges"]:
        if edge["evidence"] == "observed":
            label = f'observed {edge["count"]}x in {edge["sessions"]} sessions'
            if edge.get("status") == "inferred":
                label += " (inferred: outcome unknown)"
            lines.append(f'    {edge["from"]} ==>|{label}| {edge["to"]}')
        else:
            lines.append(f'    {edge["from"]} -->|{edge["evidence"]}| {edge["to"]}')
    return "\n".join(lines)


def view(audit: dict, observed: list[dict] | None = None) -> dict | None:
    """Map data for embedding in the HTML report (same nodes/edges as `skivaro graph --format json`); None when the files cannot be read."""
    try:
        data = build(audit, observed or None)
    except (OSError, KeyError, TypeError):
        return None
    return {**data, "note_key": "map.note_obs" if observed else "map.note"}


def html(data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return _HTML.replace("__GRAPH_DATA__", payload)

_HTML = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Skivaro · Agent skill map</title>
<style>
:root{color-scheme:light dark;
--sans:"Geist Variable",Geist,Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
--mono:"IBM Plex Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
--bg:#fbfbf9;--deep:#eff0eb;--lift:#fff;--hi:#e9eae6;--hover:#d9d9d045;--active:#d9d9d059;--subtle:#d9d9d02b;
--line:#d9d9d059;--line-in:#d9d9d08c;--fg:#1a1a1a;--muted:#646462;--faint:#81817e;
--ink:#0a7c8b;--ink-2:#0a7c8b80;--ink-3:#0a7c8b1f;--ink-t:#086a77;
--warn:#686c1c;--warn-line:#8a9030;--obs:#c2570c;--primary:#222;--on-primary:#fbfbf9;
--panel:color-mix(in srgb,var(--lift) 90%,transparent);
--shadow:0 4px 16px rgba(16,17,18,.08),0 1px 2px rgba(16,17,18,.06);
--dot:color-mix(in srgb,var(--faint) 24%,transparent);
--frame:color-mix(in srgb,var(--faint) 38%,var(--bg))}
@media (prefers-color-scheme:dark){:root{
--bg:#181818;--deep:#131313;--lift:#1f2121;--hi:#2a2c2c;--hover:#57656029;--active:#5765603d;--subtle:#5765601f;
--line:#57656038;--line-in:#5765604d;--fg:#fff;--muted:#9b9b9b;--faint:#8b8b8b;
--ink:#7fd6e3;--ink-2:#7fd6e37a;--ink-3:#7fd6e324;--ink-t:#7fd6e3;
--warn:#e4e98f;--warn-line:#c6cc63;--obs:#f2a05a;--primary:#fafafa;--on-primary:#181818;
--shadow:0 6px 20px rgba(0,0,0,.35),0 1px 2px rgba(0,0,0,.3);
--frame:#57656080}}
[hidden]{display:none!important}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:13px/1.45 var(--sans);-webkit-font-smoothing:antialiased}
button{font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer;text-align:left}
:focus-visible{outline:1.5px solid var(--ink);outline-offset:2px}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.ic{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;flex:none;display:block}
.app{display:flex;flex-direction:column;height:100%;min-height:420px}
/* header */
.bar{display:flex;align-items:center;gap:10px;height:44px;flex:none;padding:0 12px 0 16px;border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:8px}
.brand svg{width:22px;height:22px;flex:none}
.word{font-size:14px;font-weight:600;letter-spacing:-.01em}
.sep{width:1px;height:16px;background:var(--line-in)}
h1{margin:0;font-size:13px;font-weight:400;color:var(--muted);white-space:nowrap}
.badge{display:inline-flex;align-items:center;height:20px;padding:0 7px;border:1px solid var(--line-in);border-radius:4px;font:11px/16px var(--mono);color:var(--muted);white-space:nowrap}
.tabs{display:flex;gap:4px;margin-left:auto}
.tab{border-radius:6px;padding:5px 10px;font-weight:500;font-size:12px;line-height:16px;color:var(--muted)}
.tab:hover{background:var(--hover);color:var(--fg)}
.tab[aria-pressed=true]{background:var(--subtle);color:var(--fg);box-shadow:inset 0 0 0 1px var(--line-in)}
/* summary strip */
.strip{display:flex;flex-wrap:wrap;align-items:center;gap:2px 20px;flex:none;padding:7px 16px;border-bottom:1px solid var(--line)}
.stats{display:flex;flex-wrap:wrap;gap:2px 18px;margin:0;padding:0;list-style:none;font-size:12px;color:var(--muted)}
.stats b{color:var(--fg);font:500 12px var(--mono);margin-right:5px;font-variant-numeric:tabular-nums}
.stats .w b{color:var(--warn)}
.note{margin:0;margin-left:auto;font-size:12px;color:var(--muted)}
/* canvas */
.run-map{--side:272px;--inset:12px;position:relative;flex:1 1 0;min-height:0;margin:12px;overflow:hidden;border:1px solid var(--line);border-radius:10px;background:var(--bg);container:run-map/inline-size;user-select:none;touch-action:none;cursor:grab}
.run-map.panning{cursor:grabbing}
.rm-grid{position:absolute;inset:0;pointer-events:none;background-image:radial-gradient(circle,var(--dot) 1px,transparent 1.3px);background-size:24px 24px}
svg.map{position:absolute;inset:0;width:100%;height:100%;display:block}
.empty{position:absolute;inset:0;display:grid;place-items:center;text-align:center;padding:24px;color:var(--muted);cursor:default;user-select:text}
.empty p{margin:0;max-width:44ch}
/* cards and connectors */
.colh{font:500 11px var(--mono);letter-spacing:.06em;text-transform:uppercase;fill:var(--muted)}
.edge{fill:none;stroke:color-mix(in srgb,var(--ink) 50%,transparent);stroke-width:1.25;vector-effect:non-scaling-stroke}
.edge.referenced{stroke-dasharray:5 4}
.edge.observed{stroke:var(--obs);stroke-width:3;stroke-dasharray:none}
.edge.bad{stroke:color-mix(in srgb,var(--warn-line) 70%,transparent)}
.edge.on{stroke:var(--ink);stroke-width:1.75}
.edge.on.bad{stroke:var(--warn-line)}
.edge.on.observed{stroke:var(--obs);stroke-width:3.5}
.edge.dim{opacity:.07}
.node{cursor:pointer;outline:none}
.node .card{fill:var(--lift);stroke:none}
.node .head{fill:var(--deep)}
.node .rule{stroke:var(--line);vector-effect:non-scaling-stroke}
.node .frame{fill:none;stroke:var(--frame);stroke-width:1;vector-effect:non-scaling-stroke}
.node .kind{font:500 10px var(--mono);letter-spacing:.06em;text-transform:uppercase;fill:var(--muted)}
.node .cnt{font:11px var(--mono);fill:var(--muted);text-anchor:end}
.node .nm{font:500 12.5px var(--sans);fill:var(--fg)}
.node .mt{font:10.5px var(--mono);fill:var(--muted)}
.node .cic{fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round;color:var(--muted)}
.node.agent .cic{color:var(--ink)}
.node.agent .kind{fill:var(--ink-t)}
.node.unresolved .cic,.node.ambiguous .cic{color:var(--warn)}
.node.unresolved .kind,.node.ambiguous .kind{fill:var(--warn)}
.node.unresolved .frame,.node.ambiguous .frame{stroke:var(--warn-line);stroke-dasharray:4 3}
.node .sock{fill:var(--bg);stroke:var(--frame);stroke-width:1;vector-effect:non-scaling-stroke}
.node:hover .frame,.node.hot .frame{stroke:var(--ink-2);stroke-width:1.5}
.node.hot .sock{stroke:var(--ink);fill:var(--ink)}
.node.sel .frame{stroke:var(--ink);stroke-width:1.5;stroke-dasharray:none}
.node:focus-visible .frame{stroke:var(--ink);stroke-width:2.5;stroke-dasharray:none}
.node.dim,.node.nomatch{opacity:.16}
/* floating panels */
.rm-panel{position:absolute;z-index:6;top:var(--inset);right:var(--inset);bottom:var(--inset);width:var(--side);display:flex;flex-direction:column;min-height:0;border:1px solid var(--line);border-radius:8px;background:var(--panel);backdrop-filter:blur(10px);box-shadow:var(--shadow);cursor:default;user-select:text}
.pin{display:flex;flex-direction:column;min-height:0;flex:1 1 0}
.ph{display:flex;align-items:center;gap:8px;height:44px;flex:none;padding:0 8px 0 14px;border-bottom:1px solid var(--line)}
.ph h2{margin:0;font:500 14px/20px var(--sans)}
.ph .n{margin-left:auto;font:12px/16px var(--mono);color:var(--muted);font-variant-numeric:tabular-nums}
.ph .back{display:flex;align-items:center;gap:4px;margin-left:-6px;padding:4px 8px 4px 4px;border-radius:6px;font:500 12px/16px var(--sans);color:var(--muted)}
.ph .back:hover{background:var(--hover);color:var(--fg)}
.filters{display:flex;flex-direction:column;gap:6px;padding:10px 10px 8px;flex:none}
.search{position:relative;display:block}
.search .ic{position:absolute;left:9px;top:50%;margin-top:-7px;color:var(--muted);pointer-events:none}
input[type=search]{width:100%;height:30px;padding:0 10px 0 29px;font:inherit;font-size:12.5px;color:var(--fg);background:var(--lift);border:1px solid var(--line-in);border-radius:6px;-webkit-appearance:none;appearance:none}
input[type=search]::placeholder{color:var(--muted);opacity:1}
input[type=search]:hover{border-color:var(--faint)}
input[type=search]:focus-visible{outline-offset:0;border-color:var(--ink)}
.chips{display:flex;flex-wrap:wrap;gap:4px}
.chip{display:inline-flex;align-items:center;gap:5px;height:24px;padding:0 8px;border:1px solid var(--line-in);border-radius:6px;font:500 12px/16px var(--sans);color:var(--muted)}
.chip i{font:11px var(--mono);font-style:normal;font-variant-numeric:tabular-nums}
.chip:hover{background:var(--hover);color:var(--fg)}
.chip[aria-pressed=true]{background:var(--active);border-color:var(--ink-2);color:var(--fg)}
.tl{flex:1 1 0;min-height:0;overflow:auto;padding:0 6px 8px;scrollbar-width:thin}
.grp+.grp{margin-top:6px}
.grp-b{display:flex;align-items:center;gap:6px;width:100%;padding:5px 6px;border-radius:8px;font:600 12px/16px var(--sans);color:var(--muted)}
.grp-b:hover{background:var(--hover)}
.grp-b .ic{transition:transform .2s;color:var(--faint)}
.grp-b[aria-expanded=false] .ic{transform:rotate(-90deg)}
.grp-b i{margin-left:auto;font:11px var(--mono);font-style:normal;font-weight:400}
.item{display:flex;align-items:center;gap:8px;width:100%;padding:5px 6px 5px 12px;border-radius:8px;font-size:13px;line-height:20px}
.item:hover{background:var(--hover)}
.item .ic{color:var(--muted)}
.item.agent .ic{color:var(--ink)}
.item.unresolved .ic,.item.ambiguous .ic{color:var(--warn)}
.item .lb{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.item .tr{flex:none;font:11.5px var(--mono);color:var(--muted);font-variant-numeric:tabular-nums;white-space:nowrap}
.none{margin:0;padding:10px 8px;font-size:12px;color:var(--muted)}
.pfoot{flex:none;padding:8px 14px 10px;border-top:1px solid var(--line);font-size:12px;color:var(--muted)}
.scroll{flex:1 1 0;min-height:0;overflow:auto;padding:14px 14px 16px;scrollbar-width:thin}
.eyebrow{display:flex;align-items:center;gap:6px;font:500 11px/16px var(--mono);letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
.eyebrow.agent{color:var(--ink-t)}.eyebrow.unresolved,.eyebrow.ambiguous{color:var(--warn)}
.ih{margin:6px 0 2px;font:600 16px/1.3 var(--sans);word-break:break-word;text-wrap:balance}
.pathshort{margin:2px 0 8px;font-size:12px;color:var(--muted)}
code.full{display:block;margin:4px 0 8px;padding:6px 8px;background:var(--deep);border:1px solid var(--line);border-radius:6px;font:11px/1.5 var(--mono);color:var(--muted);word-break:break-all;user-select:all}
.istats{display:flex;flex-wrap:wrap;gap:2px 14px;margin:10px 0 0;font-size:12px;color:var(--muted)}
.istats b{font:500 12px var(--mono);color:var(--fg);margin-right:4px}
.btn{display:inline-flex;align-items:center;height:28px;padding:0 10px;border:1px solid var(--line-in);border-radius:6px;background:var(--lift);font-size:12px;font-weight:500;color:var(--fg);white-space:nowrap}
.btn:hover{border-color:var(--ink-2)}
.sec{margin:16px 0 4px;font:600 12px/16px var(--sans);color:var(--muted)}
.sec~.item{margin-left:-6px;width:calc(100% + 12px)}
.hint{margin:8px 0 0;font-size:12px;color:var(--muted)}
/* hud */
.foot{position:absolute;z-index:5;left:var(--inset);bottom:var(--inset);right:calc(var(--side) + var(--inset)*2);display:flex;flex-direction:row;flex-wrap:wrap;align-items:center;gap:8px;pointer-events:none}
.foot>*{pointer-events:auto}
.legend{display:flex;flex-wrap:wrap;align-items:center;gap:2px 14px;margin:0;padding:5px 10px;border:1px solid var(--line);border-radius:6px;background:var(--panel);backdrop-filter:blur(10px);box-shadow:var(--shadow);font-size:12px;color:var(--muted);pointer-events:none}
.legend span{display:inline-flex;align-items:center;gap:6px}
.legend svg{width:24px;height:10px;flex:none;overflow:visible}
.lg{stroke:var(--ink);stroke-width:1.5;fill:none}
.lg-o{stroke:var(--obs);stroke-width:3.5;fill:none}
.lg-w{stroke:var(--warn-line);stroke-width:1.2;fill:none;stroke-dasharray:3 2}
.tools{display:flex;align-items:center;gap:8px;order:-1}
.zoom{display:flex;border:1px solid var(--line);border-radius:6px;background:var(--panel);backdrop-filter:blur(10px);box-shadow:var(--shadow)}
.zoom button{width:30px;height:28px;display:grid;place-items:center;color:var(--muted)}
.zoom button+button{border-left:1px solid var(--line)}
.zoom button:hover{color:var(--fg);background:var(--hover)}
.keys{margin:0;padding:5px 10px;border:1px solid var(--line);border-radius:6px;background:var(--panel);backdrop-filter:blur(10px);box-shadow:var(--shadow);font-size:12px;color:var(--muted);pointer-events:none;white-space:nowrap}
kbd{display:inline-block;min-width:16px;padding:0 4px;border:1px solid var(--line-in);border-radius:4px;background:var(--lift);font:11px/15px var(--mono);color:var(--fg);text-align:center}
/* matrix */
.mxwrap{position:absolute;inset:0 calc(var(--side) + var(--inset)*2) 0 0;display:flex;flex-direction:column;cursor:default;user-select:text}
.mxwrap .legend{margin:12px 0 0 12px;align-self:flex-start;box-shadow:none;background:var(--bg)}
.mxscroll{flex:1 1 0;min-height:0;overflow:auto;margin:10px 0 12px 12px;border:1px solid var(--line);border-radius:8px;background:var(--bg);scrollbar-width:thin}
table.matrix{border-collapse:separate;border-spacing:0;font-size:12px}
.matrix th,.matrix td{padding:0;border-bottom:1px solid var(--line);border-right:1px solid var(--line);text-align:center}
.matrix thead th{position:sticky;top:0;background:var(--deep);z-index:2;vertical-align:bottom;height:132px}
.matrix thead th:first-child{left:0;z-index:4;min-width:140px}
.matrix tbody th{position:sticky;left:0;background:var(--bg);text-align:left;white-space:nowrap;z-index:1}
.matrix th button{width:100%;padding:4px 8px;font:500 12px var(--mono);color:var(--muted)}
.matrix th button:hover{color:var(--fg)}
.matrix thead th button{writing-mode:vertical-rl;transform:rotate(180deg);height:128px;max-height:128px;width:26px;padding:8px 3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.matrix tbody th button{max-width:220px;overflow:hidden;text-overflow:ellipsis}
.matrix td{width:26px;height:26px;min-width:26px}
.matrix td.mark{cursor:pointer}
.mk{display:block;width:9px;height:9px;border-radius:2px;margin:0 auto;border:1.2px solid var(--ink)}
.mk.decl{background:var(--ink)}
.mk.obs{background:var(--obs);border-color:var(--obs)}
.matrix .agentrow button{color:var(--ink-t)}
.matrix .skill-col button{color:var(--fg)}
.matrix .unresolved-col button,.matrix .ambiguous-col button{color:var(--warn);text-decoration:underline dashed}
.matrix .hl,.matrix .hl button{background:var(--active)}
.matrix thead th.hl,.matrix tbody th.hl{background:var(--hi)}
.matrix td.mark:hover .mk,.matrix td.mark:focus-visible .mk{transform:scale(1.25)}
.matrix .dim{opacity:.3}
/* narrow canvas: panel docks to the bottom as in the reference */
@container run-map (max-width:760px){
.rm-panel{top:auto;left:var(--inset);width:auto;height:46%}
.foot{right:var(--inset);bottom:calc(46% + var(--inset)*2)}
.keys{display:none}
.mxwrap{inset:0 0 calc(46% + var(--inset)) 0}
.filters{flex-direction:row;flex-wrap:wrap;align-items:center;padding:8px 10px 6px}
.search{flex:1 1 200px}
.pfoot{display:none}
}
@media (max-width:600px){
.bar{padding:0 10px}h1,.sep{display:none}
.strip{padding:6px 10px}.note{margin-left:0}
.run-map{margin:8px}
}
@media (prefers-reduced-motion:no-preference){.edge,.node,.chip,.item,.btn,.tab,.matrix td,.matrix th{transition:opacity .25s ease,stroke .2s ease,stroke-width .2s ease,fill .2s ease,background-color .15s ease,border-color .15s ease,color .15s ease}}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important;scroll-behavior:auto!important}}
@media (forced-colors:active){.node .frame,.edge,.node .sock{stroke:CanvasText}.node .card{fill:Canvas}.edge.dim,.node.dim{opacity:.3}}
</style></head><body>
<div class="app">
<header class="bar">
<div class="brand"><svg viewBox="0 0 22 22" aria-hidden="true"><rect width="22" height="22" rx="6" fill="var(--primary)"/><path d="M6.5 7.5C12 7.5 10 14.5 15.5 14.5" fill="none" stroke="var(--on-primary)" stroke-width="1.5" stroke-linecap="round"/><circle cx="6.5" cy="7.5" r="2.1" fill="var(--on-primary)"/><circle cx="15.5" cy="14.5" r="2.1" fill="var(--on-primary)"/></svg><span class="word">Skivaro</span></div>
<span class="sep"></span><h1>Agent / skill map</h1><span class="badge" id="badge" title="Built from files on disk; nothing was run.">Static view</span>
<div class="tabs" role="group" aria-label="View"><button type="button" class="tab" id="tab-map" aria-pressed="true">Map</button><button type="button" class="tab" id="tab-matrix" aria-pressed="false">Matrix</button></div>
</header>
<div class="strip"><ul class="stats" id="summary" aria-label="Summary"></ul><p class="note">Static declarations and literal references only — execution was not observed.<span id="obs-note" hidden> Observed edges come from traces and still mean the skill file was read, not that it was followed. Failed reads draw no edge; edges resting only on reads with no logged tool result are marked “outcome unknown” (inferred).</span></p></div>
<main class="run-map" id="rm">
<div class="rm-grid" id="grid"></div>
<section id="view-map" aria-label="Agent to skill map">
<svg class="map" id="map" role="group" aria-label="Linked agents and skills"><g id="world"></g></svg>
<div class="empty" id="map-empty" hidden></div>
</section>
<section class="mxwrap" id="view-matrix" aria-label="Agent by skill matrix" hidden>
<p class="legend"><span><span class="mk decl" style="width:9px;margin:0"></span>declared in frontmatter</span><span><span class="mk" style="width:9px;margin:0"></span>literal reference only</span><span id="lgm-obs" hidden><span class="mk obs" style="width:9px;margin:0"></span>observed in traces</span><span>Declared and referenced shows the filled marker.</span></p>
<div class="mxscroll" id="matrix"></div>
</section>
<aside class="rm-panel" id="panel" aria-label="Agents and skills">
<div id="p-list" class="pin">
<div class="ph"><h2>Nodes</h2><span class="n" id="p-count"></span></div>
<div class="filters">
<label class="search"><span class="sr">Search name, path or kind</span><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z"/><path d="M21 21l-5-5"/></svg><input id="search" type="search" placeholder="Search name, path or kind" autocomplete="off"></label>
<div class="chips" id="f-link" role="group" aria-label="Filter by links"></div>
<div class="chips" id="f-kind" role="group" aria-label="Filter by kind"></div>
</div>
<p class="sr" id="nomatch" role="status"></p>
<div class="tl" id="tl"></div>
<div class="pfoot">Hover a node to trace its links. Click to open details.</div>
</div>
<div id="p-insp" class="pin" hidden></div>
</aside>
<div class="foot" id="foot">
<p class="legend" id="lg-map"><span><svg viewBox="0 0 24 10" aria-hidden="true"><path class="lg" d="M1 5h22"/></svg>declared in frontmatter</span><span><svg viewBox="0 0 24 10" aria-hidden="true"><path class="lg" d="M1 5h22" stroke-dasharray="5 4"/></svg>literal reference</span><span id="lg-obs" hidden><svg viewBox="0 0 24 10" aria-hidden="true"><path class="lg-o" d="M1 5h22"/></svg>observed in traces</span><span><svg viewBox="0 0 24 10" aria-hidden="true"><rect class="lg-w" x="1" y="1" width="22" height="8" rx="2"/></svg>unresolved or ambiguous name (including agent files that share a name)</span></p>
<div class="tools" id="tools"><div class="zoom"><button type="button" id="z-out" aria-label="Zoom out"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14"/></svg></button><button type="button" id="z-in" aria-label="Zoom in"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M12 5v14"/></svg></button><button type="button" id="z-fit" aria-label="Fit the map" title="Fit the map (f)"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/></svg></button></div>
<p class="keys"><kbd>f</kbd> fit · <kbd>j</kbd><kbd>k</kbd> next / previous · <kbd>Esc</kbd> clear</p></div>
</div>
</main>
</div>
<script>
const data=__GRAPH_DATA__;
const NS='http://www.w3.org/2000/svg',$=id=>document.getElementById(id);
function mk(tag,attrs,txt,svg){const e=svg?document.createElementNS(NS,tag):document.createElement(tag);for(const k in (attrs||{}))e.setAttribute(k,attrs[k]);if(txt!==undefined)e.textContent=txt;return e}
const ICONS={agent:['M5 9h14a1 1 0 0 1 1 1v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-8a1 1 0 0 1 1-1z','M12 9V5','M12 4h.01','M9 14h.01','M15 14h.01','M2 13v3','M22 13v3'],skill:['M13 2L4 14h7l-1 8 9-12h-7l1-8z'],warn:['M12 3l10 18H2L12 3z','M12 10v5','M12 18h.01'],back:['M15 5l-7 7 7 7'],down:['M6 9l6 6 6-6']};
const kindLabel=n=>n.ambiguous?'ambiguous agent':n.kind,kclass=n=>n.ambiguous?'agent ambiguous':n.kind;
const iconOf=n=>n.ambiguous?'warn':n.kind==='agent'?'agent':n.kind==='skill'?'skill':'warn';
function ic(name,cls){const s=mk('svg',{viewBox:'0 0 24 24',class:cls||'ic','aria-hidden':'true'},undefined,true);for(const d of ICONS[name])s.appendChild(mk('path',{d},undefined,true));return s}
function empty(host,text){host.replaceChildren();host.appendChild(mk('p',{},text))}
const byId=new Map(data.nodes.map(n=>[n.id,n]));
// merge parallel edges into one link per agent/skill pair
const links=new Map(),adj=new Map(data.nodes.map(n=>[n.id,new Map()]));
for(const e of data.edges){const k=e.from+'|'+e.to;let l=links.get(k);if(!l){l={a:e.from,s:e.to,ev:new Set(),obs:null};links.set(k,l)}l.ev.add(e.evidence);if(e.evidence==='observed')l.obs={n:e.count,m:e.sessions,u:e.status==='inferred'};adj.get(e.from).set(e.to,l);adj.get(e.to).set(e.from,l)}
const obsText=l=>'observed '+l.obs.n+(l.obs.n===1?' time':' times')+' in '+l.obs.m+(l.obs.m===1?' session':' sessions')+(l.obs.u?' (inferred: outcome unknown)':'');
const evText=l=>[...['declared','referenced'].filter(x=>l.ev.has(x)),...(l.obs?[obsText(l)]:[])].join(' + ');
const hasObs=data.edges.some(e=>e.evidence==='observed');
if(hasObs){for(const i of ['obs-note','lg-obs','lgm-obs'])$(i).hidden=false;$('badge').textContent='Static + trace';$('badge').title='Files on disk plus edges observed in trace logs.'}
const deg=n=>adj.get(n.id).size,cmp=(a,b)=>a.name.localeCompare(b.name);
const isAgent=n=>n.kind==='agent',linked=n=>deg(n)>0,kindKey=n=>n.ambiguous?'bad':n.kind==='agent'?'agent':n.kind==='skill'?'skill':'bad';
const agents=data.nodes.filter(isAgent),others=data.nodes.filter(n=>!isAgent(n));
const lAgents=agents.filter(linked).sort((a,b)=>deg(b)-deg(a)||cmp(a,b));
const aIdx=new Map(lAgents.map((n,i)=>[n.id,i]));
const bary=n=>{let t=0;for(const k of adj.get(n.id).keys())t+=aIdx.get(k);return t/deg(n)};
const lSkills=others.filter(linked).map(n=>({n,b:bary(n)})).sort((x,y)=>x.b-y.b||cmp(x.n,y.n)).map(x=>x.n);
const unlinkedAgents=agents.filter(n=>!linked(n)).sort(cmp),unlinkedSkills=others.filter(n=>n.kind==='skill'&&!linked(n)).sort(cmp);
const ambAgents=lAgents.filter(n=>n.ambiguous),realAgents=agents.filter(n=>!n.ambiguous);
const GROUPS=[['agent','Agents',[...lAgents.filter(n=>!n.ambiguous),...unlinkedAgents]],['skill','Skills',[...lSkills.filter(n=>n.kind==='skill'),...unlinkedSkills]],['bad','Unresolved / ambiguous',[...ambAgents,...lSkills.filter(n=>n.kind!=='skill')]]];
const used=others.filter(n=>n.kind==='skill'&&linked(n)).length,bad=others.filter(n=>n.kind!=='skill').length+ambAgents.length;
for(const [v,l,c] of [[realAgents.length,'agents',''],[used,'skills used by agents',''],[unlinkedSkills.length,'skills not referenced',''],[bad,'unresolved / ambiguous',bad?'w':'']]){const li=mk('li',{class:c});li.append(mk('b',{},String(v)),document.createTextNode(l));$('summary').appendChild(li)}
// state
let pinned=null,hover=null,q='',fLink='all',fKind='all',view='map';
const shut=new Set();
const match=n=>!q||(n.name+' '+n.path+' '+kindLabel(n)).toLowerCase().includes(q);
const visible=n=>match(n)&&(fLink==='all'||(fLink==='linked')===linked(n))&&(fKind==='all'||kindKey(n)===fKind);
const short=p=>p.split(/[\\/]/).filter(Boolean).slice(-3).join('/');
const nodeEls=new Map(),edgeEls=[],rowEls=new Map(),colEls=new Map(),itemEls=new Map();
const meta=n=>n.path?'…/'+short(n.path):n.ambiguous?n.files+' agent files share this name':n.kind==='ambiguous'?'several skills share this name':'no skill with this name';
function label(n){return kindLabel(n)+': '+n.name+(n.path?' — '+n.path:'')+' ('+deg(n)+' links)'}
const linkCount=n=>deg(n)?deg(n)+(deg(n)===1?' link':' links'):'not linked';
function select(id){pinned=id;hover=null;sync();if(id){reveal(id);if(document.activeElement===document.body){const b=document.querySelector('#p-insp .back');if(b)b.focus()}}}
function toggle(id){select(pinned===id?null:id)}
function hook(el,id){el.addEventListener('mouseenter',()=>{hover=id;apply()});el.addEventListener('mouseleave',()=>{hover=null;apply()});el.addEventListener('focus',()=>{hover=id;apply()});el.addEventListener('blur',()=>{hover=null;apply()})}
// map: agents on the left, skills on the right, drawn as cards
const CW=232,CH=46,PITCH=54,TOP=34,RX=CW+180,rows=Math.max(lAgents.length,lSkills.length);
const WW=RX+CW,WH=TOP+Math.max(rows,1)*PITCH-(PITCH-CH);
const P=new Map(),map=$('map'),world=$('world'),rm=$('rm'),grid=$('grid'),panel=$('panel');
lAgents.forEach((n,i)=>P.set(n.id,{x:0,y:TOP+i*PITCH}));lSkills.forEach((n,i)=>P.set(n.id,{x:RX,y:TOP+i*PITCH}));
const vw={k:1,x:0,y:0};let fitted=true;
if(!lAgents.length){map.setAttribute('hidden','');$('foot').hidden=true;const h=$('map-empty');h.hidden=false;empty(h,data.nodes.length?'No agent links found. Use the Not linked filter in the panel to list unlinked nodes.':'No agents or skills found in this scope.')}
else{
const edgeG=mk('g',{},undefined,true),nodeG=mk('g',{},undefined,true);world.append(edgeG,nodeG);
for(const [x,t,n] of [[0,'Agents',lAgents.length],[RX,'Skills',lSkills.length]])world.insertBefore(mk('text',{class:'colh',x,y:16},t+' · '+n,true),edgeG);
for(const l of links.values()){const a=P.get(l.a),s=P.get(l.s),y1=a.y+CH/2,y2=s.y+CH/2,m=(CW+RX)/2;const p=mk('path',{class:'edge '+(byId.get(l.s).kind==='skill'&&!byId.get(l.a).ambiguous?'':'bad ')+(l.obs?'observed':l.ev.has('declared')?'declared':'referenced'),d:'M'+CW+' '+y1+' C'+m+' '+y1+' '+m+' '+y2+' '+RX+' '+y2},undefined,true);edgeG.appendChild(p);edgeEls.push({l,p})}
const clip=(t,full,max)=>{t.textContent=full;if(!t.getComputedTextLength||t.getComputedTextLength()<=max)return;let s=full;while(s.length>1&&t.getComputedTextLength()>max){s=s.slice(0,-1);t.textContent=s+'…'}};
const todo=[];
for(const n of [...lAgents,...lSkills]){const p=P.get(n.id),g=mk('g',{class:'node '+kclass(n),tabindex:'0',role:'button','aria-pressed':'false','aria-label':label(n),transform:'translate('+p.x+' '+p.y+')'},undefined,true);
g.appendChild(mk('title',{},label(n),true));
g.appendChild(mk('rect',{class:'card',width:CW,height:CH,rx:6},undefined,true));
g.appendChild(mk('path',{class:'head',d:'M0 17V6a6 6 0 0 1 6-6h'+(CW-12)+'a6 6 0 0 1 6 6v11z'},undefined,true));
g.appendChild(mk('path',{class:'rule',d:'M0 17H'+CW},undefined,true));
const gi=ic(iconOf(n),'cic');gi.setAttribute('x',8);gi.setAttribute('y',3);gi.setAttribute('width',12);gi.setAttribute('height',12);g.appendChild(gi);
g.appendChild(mk('text',{class:'kind',x:26,y:12},kindLabel(n),true));
g.appendChild(mk('text',{class:'cnt',x:CW-9,y:12},linkCount(n),true));
const nm=mk('text',{class:'nm',x:10,y:30},'',true),mt=mk('text',{class:'mt',x:10,y:41},'',true);g.append(nm,mt);todo.push([nm,n.name,mt,meta(n)]);
g.appendChild(mk('rect',{class:'frame',width:CW,height:CH,rx:6},undefined,true));
g.appendChild(mk('circle',{class:'sock',cx:isAgent(n)?CW:0,cy:CH/2,r:3.2},undefined,true));
g.addEventListener('click',e=>{e.stopPropagation();toggle(n.id)});g.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();toggle(n.id)}});hook(g,n.id);nodeG.appendChild(g);nodeEls.set(n.id,g)}
for(const [nm,a,mt,b] of todo){clip(nm,a,CW-20);clip(mt,b,CW-20)}
}
// pan and zoom
function setT(){world.setAttribute('transform','translate('+vw.x+' '+vw.y+') scale('+vw.k+')');grid.style.backgroundPosition=vw.x+'px '+vw.y+'px'}
function area(){const r=rm.getBoundingClientRect();if(panel.offsetWidth<r.width*.6)return{w:Math.max(160,panel.offsetLeft-12),h:r.height};return{w:r.width,h:Math.max(120,panel.offsetTop-12)}}
function fit(){if(!lAgents.length||view!=='map')return;const r0=rm.getBoundingClientRect(),a=area(),aw=Math.max(120,a.w-48),ah=Math.max(120,a.h-24-52);vw.k=Math.min(1.1,Math.max(a.w<r0.width*.9?.75:.6,Math.min(aw/WW,ah/WH)));vw.x=24+Math.max(0,(aw-WW*vw.k)/2);vw.y=24+Math.max(0,(ah-WH*vw.k)/2);fitted=true;setT()}
function zoomAt(cx,cy,f){const nk=Math.min(2.5,Math.max(.25,vw.k*f)),r=nk/vw.k;vw.x=cx-(cx-vw.x)*r;vw.y=cy-(cy-vw.y)*r;vw.k=nk;fitted=false;setT()}
function reveal(id){const p=P.get(id);if(!p||view!=='map')return;const a=area(),sx=vw.x+p.x*vw.k,sy=vw.y+p.y*vw.k,w=CW*vw.k,h=CH*vw.k;
if(sx>=8&&sy>=8&&sx+w<=a.w-8&&sy+h<=a.h-56)return;vw.x=Math.round((a.w-w)/2-p.x*vw.k);vw.y=Math.round((a.h-56-h)/2-p.y*vw.k);fitted=false;setT()}
if(lAgents.length){
let drag=null;
map.addEventListener('pointerdown',e=>{if(e.button!==0||e.target.closest('.node'))return;drag={x:e.clientX,y:e.clientY,ox:vw.x,oy:vw.y,moved:false};map.setPointerCapture(e.pointerId)});
map.addEventListener('pointermove',e=>{if(!drag)return;const dx=e.clientX-drag.x,dy=e.clientY-drag.y;if(!drag.moved&&Math.hypot(dx,dy)<4)return;drag.moved=true;rm.classList.add('panning');vw.x=drag.ox+dx;vw.y=drag.oy+dy;fitted=false;setT()});
const end=e=>{if(!drag)return;const d=drag;drag=null;rm.classList.remove('panning');if(!d.moved&&e.type==='pointerup'&&pinned)select(null)};
map.addEventListener('pointerup',end);map.addEventListener('pointercancel',end);
map.addEventListener('wheel',e=>{e.preventDefault();const r=rm.getBoundingClientRect();if(e.ctrlKey||e.metaKey)zoomAt(e.clientX-r.left,e.clientY-r.top,Math.exp(-e.deltaY*(e.deltaMode?.05:.01)));else{vw.x-=e.deltaX;vw.y-=e.deltaY;fitted=false;setT()}},{passive:false});
$('z-in').addEventListener('click',()=>{const a=area();zoomAt(a.w/2,a.h/2,1.25)});$('z-out').addEventListener('click',()=>{const a=area();zoomAt(a.w/2,a.h/2,.8)});$('z-fit').addEventListener('click',fit);
if(window.ResizeObserver)new ResizeObserver(()=>{if(fitted)fit()}).observe(rm);else addEventListener('resize',()=>{if(fitted)fit()});
fit()}
// matrix
(function(){const host=$('matrix');if(!lAgents.length){empty(host,'No agent links to show.');return}
const t=mk('table',{class:'matrix'}),cap=mk('caption',{class:'sr'},'Rows are agents, columns are skills.');t.appendChild(cap);
const hr=mk('tr');hr.appendChild(mk('th',{scope:'col'},''));
for(const s of lSkills){const th=mk('th',{scope:'col',class:s.kind+'-col skill-col','data-c':s.id}),b=mk('button',{type:'button',title:s.name+' ('+s.kind+')'},s.name);b.addEventListener('click',()=>toggle(s.id));hook(b,s.id);th.appendChild(b);hr.appendChild(th);colEls.set(s.id,[th])}
t.appendChild(mk('thead')).appendChild(hr);const tb=mk('tbody');
for(const a of lAgents){const tr=mk('tr'),th=mk('th',{scope:'row',class:'agentrow'+(a.ambiguous?' ambiguous-col':''),'data-r':a.id}),b=mk('button',{type:'button',title:a.ambiguous?a.name+' ('+a.files+' agent files share this name; trace cannot tell which)':a.name},a.ambiguous?a.name+' (ambiguous)':a.name);b.addEventListener('click',()=>toggle(a.id));hook(b,a.id);th.appendChild(b);tr.appendChild(th);rowEls.set(a.id,[tr]);
for(const s of lSkills){const l=adj.get(a.id).get(s.id),td=mk('td',{'data-r':a.id,'data-c':s.id});if(l){td.className='mark';td.tabIndex=0;td.appendChild(mk('span',{class:'mk '+(l.obs?'obs':l.ev.has('declared')?'decl':'ref')}));td.setAttribute('aria-label',a.name+' and '+s.name+': '+evText(l));td.title=a.name+' → '+s.name+': '+evText(l);const on=()=>hl(a.id,s.id),off=()=>hl();td.addEventListener('focus',on);td.addEventListener('blur',off);td.addEventListener('click',()=>toggle(a.id))}
tr.appendChild(td);colEls.get(s.id).push(td)}tb.appendChild(tr)}
t.appendChild(tb);t.addEventListener('mouseover',e=>{const td=e.target.closest('td');if(td)hl(td.dataset.r,td.dataset.c);else hl()});t.addEventListener('mouseleave',()=>hl());host.appendChild(t)})();
function hl(r,c){for(const e of document.querySelectorAll('.matrix .hl'))e.classList.remove('hl');if(!r)return;for(const e of rowEls.get(r)[0].children)e.classList.add('hl');for(const e of colEls.get(c))e.classList.add('hl')}
// panel: filters, list, inspector
function chips(host,opts,get,set){host.replaceChildren();const bs=[];for(const [v,t,c] of opts){const b=mk('button',{type:'button',class:'chip'},t);if(c!==undefined)b.appendChild(mk('i',{},String(c)));b.addEventListener('click',()=>{set(v);for(const [x,e] of bs)e.setAttribute('aria-pressed',String(x===get()));sync()});bs.push([v,b]);host.appendChild(b)}for(const [x,e] of bs)e.setAttribute('aria-pressed',String(x===get()))}
chips($('f-link'),[['all','All',data.nodes.length],['linked','Linked',data.nodes.filter(linked).length],['unlinked','Not linked',data.nodes.filter(n=>!linked(n)).length]],()=>fLink,v=>{fLink=v});
chips($('f-kind'),[['all','Any kind'],['agent','Agent',realAgents.length],['skill','Skill',others.filter(n=>n.kind==='skill').length],['bad','Unresolved / ambiguous',bad]].filter(o=>o[0]!=='bad'||bad),()=>fKind,v=>{fKind=v});
function item(n,l){const b=mk('button',{type:'button',class:'item '+kclass(n),title:n.name+(n.path?' — '+n.path:''),'aria-label':kindLabel(n)+' '+n.name+', '+(l?evText(l):linkCount(n))});b.appendChild(ic(iconOf(n)));b.appendChild(mk('span',{class:'lb'},n.name));b.appendChild(mk('span',{class:'tr'},l?evText(l):String(deg(n))));return b}
let order=[];
function renderList(){const host=$('tl');host.replaceChildren();itemEls.clear();order=[];let shown=0;
for(const [key,title,all] of GROUPS){const list=all.filter(visible);if(!all.length)continue;shown+=list.length;const g=mk('div',{class:'grp'}),closed=shut.has(key),hb=mk('button',{type:'button',class:'grp-b','aria-expanded':String(!closed)});hb.append(ic('down'),document.createTextNode(title),mk('i',{},String(list.length)));
hb.addEventListener('click',()=>{if(shut.has(key))shut.delete(key);else shut.add(key);renderList()});g.appendChild(hb);
if(!closed)for(const n of list){const b=item(n);b.addEventListener('click',()=>select(n.id));hook(b,n.id);itemEls.set(n.id,b);g.appendChild(b)}
for(const n of list)order.push(n);host.appendChild(g)}
if(!shown)host.appendChild(mk('p',{class:'none'},data.nodes.length?'No nodes match.':'No agents or skills found.'));
$('p-count').textContent=shown+' of '+data.nodes.length;
$('nomatch').textContent=shown?'':'No agents or skills match the current search and filters.'}
function copy(text,btn){const done=()=>{btn.textContent='Copied';setTimeout(()=>{btn.textContent='Copy path'},1200)};if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(text).then(done,()=>fallback())}else fallback();function fallback(){const code=btn.previousElementSibling,r=document.createRange();r.selectNodeContents(code);const s=getSelection();s.removeAllRanges();s.addRange(r);try{document.execCommand('copy')&&done()}catch(e){}}}
function renderInsp(){const n=pinned&&byId.get(pinned),host=$('p-insp'),list=$('p-list');list.hidden=!!n;host.hidden=!n;host.replaceChildren();if(!n)return;
const ph=mk('div',{class:'ph'}),back=mk('button',{type:'button',class:'back','aria-label':'Back to all nodes'});back.append(ic('back'),document.createTextNode('Nodes'));back.addEventListener('click',()=>select(null));ph.appendChild(back);host.appendChild(ph);
const sc=mk('div',{class:'scroll','aria-live':'polite'});host.appendChild(sc);
const ey=mk('div',{class:'eyebrow '+kclass(n)});ey.append(ic(iconOf(n)),document.createTextNode(kindLabel(n)));sc.append(ey,mk('h2',{class:'ih'},n.name));
if(n.path){sc.appendChild(mk('p',{class:'pathshort',title:n.path},'…/'+short(n.path)));sc.appendChild(mk('code',{class:'full'},n.path));const b=mk('button',{type:'button',class:'btn'},'Copy path');b.addEventListener('click',()=>copy(n.path,b));sc.appendChild(b)}
else sc.appendChild(mk('p',{class:'hint'},n.ambiguous?n.files+' agent files share this name; trace cannot tell which, so observed edges are attached here and to none of them.':n.kind==='agent'?'Not in the scanned agent files; seen only in traces.':n.kind==='ambiguous'?'Several skills share this name, so none is linked.':'No skill with this name was found.'));
const ls=[...adj.get(n.id).entries()].sort((x,y)=>cmp(byId.get(x[0]),byId.get(y[0]))),dec=ls.filter(x=>x[1].ev.has('declared')).length,obs=ls.filter(x=>x[1].obs);
const st=mk('p',{class:'istats'});for(const [v,t] of [[ls.length,'links'],[dec,'declared'],[ls.length-dec,'referenced only'],...(hasObs?[[obs.length,'observed']]:[])]){const s=mk('span');s.append(mk('b',{},String(v)),document.createTextNode(t));st.appendChild(s)}sc.appendChild(st);
if(obs.length){sc.appendChild(mk('h3',{class:'sec'},'Observed in traces ('+obs.length+')'));for(const [k,l] of obs)sc.appendChild(mk('p',{class:'hint'},byId.get(k).name+': '+obsText(l)));sc.appendChild(mk('p',{class:'hint'},'The skill file was read; that does not prove it was followed.'));if(obs.some(([k,l])=>l.obs.u))sc.appendChild(mk('p',{class:'hint'},'Outcome unknown: the log has no tool result for these reads, so the edge is inferred. Failed reads are not drawn.'))}
sc.appendChild(mk('h3',{class:'sec'},(isAgent(n)?'Linked skills':'Linked agents')+' ('+ls.length+')'));
if(!ls.length)sc.appendChild(mk('p',{class:'hint'},n.kind==='agent'?'Not linked: this agent declares or references no skill.':'Not linked: no agent declares or references this skill.'));
for(const [k,l] of ls){const b=item(byId.get(k),l);b.addEventListener('click',()=>select(k));sc.appendChild(b)}
host.appendChild(mk('div',{class:'pfoot'},'Esc to go back. j / k step through nodes.'))}
// highlight and trace
function apply(){const id=hover||pinned,nb=id?new Set([id,...adj.get(id).keys()]):null;
for(const [k,g] of nodeEls){g.classList.toggle('dim',!!nb&&!nb.has(k));g.classList.toggle('sel',k===pinned);g.classList.toggle('hot',k===id);g.classList.toggle('nomatch',!visible(byId.get(k)));g.setAttribute('aria-pressed',String(k===pinned))}
for(const {l,p} of edgeEls){const on=!!id&&(l.a===id||l.s===id),off=!id&&!(visible(byId.get(l.a))&&visible(byId.get(l.s)));p.classList.toggle('on',on);p.classList.toggle('dim',(!!id&&!on)||off);if(on)p.parentNode.appendChild(p)}
for(const [k,[tr]] of rowEls){tr.classList.toggle('dim',(!!nb&&!nb.has(k))||!visible(byId.get(k)))}
for(const [k,els] of colEls){const off=(!!nb&&!nb.has(k))||!visible(byId.get(k));for(const e of els)e.classList.toggle('dim',off)}}
function sync(){renderInsp();renderList();apply()}
function setView(v){view=v;for(const k of ['map','matrix']){$('view-'+k).hidden=k!==v;$('tab-'+k).setAttribute('aria-pressed',String(k===v))}$('grid').hidden=v!=='map';$('lg-map').hidden=v!=='map';$('tools').hidden=v!=='map';if(v==='map'&&fitted)fit()}
$('tab-map').addEventListener('click',()=>setView('map'));$('tab-matrix').addEventListener('click',()=>setView('matrix'));
function step(d){if(!order.length)return;const i=order.findIndex(n=>n.id===pinned);select(order[i<0?(d>0?0:order.length-1):(i+d+order.length)%order.length].id)}
function leave(){const id=pinned;select(null);const t=itemEls.get(id)||nodeEls.get(id);if(t&&(document.activeElement===document.body||!document.activeElement.isConnected||panel.contains(document.activeElement)))t.focus()}
document.addEventListener('keydown',e=>{if(e.ctrlKey||e.metaKey||e.altKey)return;const t=e.target;if(t&&t.closest&&t.closest('input,textarea'))return;
if(e.key==='Escape'){if(pinned)leave()}else if(e.key==='f'||e.key==='F'){fit()}else if(e.key==='j')step(1);else if(e.key==='k')step(-1)});
$('search').addEventListener('input',e=>{q=e.target.value.trim().toLowerCase();sync()});
$('search').addEventListener('keydown',e=>{if(e.key==='Escape'){if(e.target.value){e.target.value='';q='';sync()}else e.target.blur()}});
sync();setView('map');
</script></body></html>'''

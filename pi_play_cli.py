import json
import os
import sys
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BRIDGE_URL = os.environ.get("YGO_BRIDGE_URL", "http://127.0.0.1:19233/call")


def call(name: str, arguments: dict | None = None, timeout: float = 120.0) -> dict:
    body = json.dumps({"name": name, "arguments": arguments or {}}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BRIDGE_URL, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def pretty_state(snap: dict) -> str:
    lines = []
    lines.append(f"STAGE: {snap.get('stage')} | connected={snap.get('connected')} | retry={snap.get('retry_count')} | err={snap.get('last_error')}")
    lob = snap.get("lobby", {})
    lines.append(f"LOBBY: slot={lob.get('self_slot')} host={lob.get('is_host')} mode={lob.get('room_mode')} players={lob.get('players')}")
    d = snap.get("duel", {})
    ms = d.get("match_score", {})
    lines.append(f"MATCH: game={ms.get('game_number')} score={ms.get('me')}-{ms.get('opponent')} (draws={ms.get('draws')})")
    lines.append(f"DUEL: T{d.get('turn')} {d.get('turn_player')} {d.get('phase')} | first={d.get('is_first')} | LP={d.get('lp')} | Time={d.get('time_left')}")
    me = d.get("me", {})
    opp = d.get("opponent", {})
    lines.append(f"ME HAND ({len(me.get('hand', []))}): " + ", ".join(f"[{i}] {c['name']}({c['code']})" for i, c in enumerate(me.get("hand", []))))
    lines.append("ME MZ: " + ", ".join(f"seq{c['sequence']}:{c['name']}({c.get('atk','?')}/{c.get('def','?')},{c['position']})" for c in me.get("monster_zone", [])))
    lines.append("ME SZ: " + ", ".join(f"seq{c['sequence']}:{c['name']}({c['position']})" for c in me.get("spell_zone", [])))
    lines.append(f"ME GY({len(me.get('grave', []))}): " + ", ".join(c["name"] for c in me.get("grave", [])))
    lines.append(f"OPP HAND={opp.get('hand_count')} | OPP MZ: " + ", ".join(f"seq{c['sequence']}:{c['name']}({c.get('atk','?')}/{c.get('def','?')},{c['position']})" for c in opp.get("monster_zone", [])))
    lines.append("OPP SZ: " + ", ".join(f"seq{c['sequence']}:{c['name']}({c['position']})" for c in opp.get("spell_zone", [])))
    lines.append(f"OPP GY({len(opp.get('grave', []))}): " + ", ".join(c["name"] for c in opp.get("grave", [])))
    if d.get("chains"):
        lines.append("CHAINS: " + json.dumps(d["chains"], ensure_ascii=False))
    if snap.get("events"):
        lines.append("EVENTS:")
        for ev in snap["events"][-25:]:
            lines.append(f"  [{ev['id']}] {ev['kind']}: {ev['summary']}")
    if "batch_status" in snap:
        lines.append(
            f"BATCH: status={snap.get('batch_status')} executed={snap.get('batch_executed')}/{snap.get('batch_total')}"
            + (f" reason={snap.get('batch_stop_reason')}" if snap.get("batch_stop_reason") else "")
        )
    lines.append("PENDING_PROMPT: " + json.dumps(snap.get("pending_prompt"), ensure_ascii=False, indent=2))
    return "\n".join(lines)


def main():
    cmd = sys.argv[1]
    if cmd == "call":
        name = sys.argv[2]
        args = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
        out = call(name, args)
        if out.get("ok") and isinstance(out.get("result"), dict) and "stage" in out["result"]:
            print(pretty_state(out["result"]))
        else:
            print(json.dumps(out, ensure_ascii=False, indent=2))
    elif cmd == "batch":
        actions = json.loads(sys.argv[2])
        out = call("ygo_act_batch", {"actions": actions})
        if out.get("ok") and isinstance(out.get("result"), dict) and "stage" in out["result"]:
            print(pretty_state(out["result"]))
        else:
            print(json.dumps(out, ensure_ascii=False, indent=2))
    elif cmd == "wait_ready":
        # Wait in chunks until prompt arrives or stage changes out of lobby
        while True:
            out = call("ygo_wait_for_prompt", {"timeout_sec": 30.0}, timeout=40.0)
            res = out.get("result", {})
            if res.get("pending_prompt") or res.get("stage") in ("ended", "disconnected") or not res.get("connected"):
                print(pretty_state(res))
                break


if __name__ == "__main__":
    main()

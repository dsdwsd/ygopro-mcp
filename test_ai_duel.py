import json
import os
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ygopro_core import CardDatabase, YgoProClient

YGO_DIR = Path(os.environ.get("YGO_DATA_DIR") or (Path(__file__).resolve().parent / "data"))


def choose_heuristic_action(snap: dict, state_mem: dict) -> dict:
    p = snap["pending_prompt"]
    ptype = p["prompt_type"]
    turn = snap["duel"]["turn"]
    if state_mem.get("turn") != turn:
        state_mem["turn"] = turn
        state_mem["idle_steps"] = 0

    if ptype == "SelectHand":
        return {"choice": 2}
    if ptype == "SelectTp":
        return {"go_first": True}
    if ptype == "RockPaperScissors":
        return {"choice": 2}
    if ptype == "SelectIdleCmd":
        state_mem["idle_steps"] = state_mem.get("idle_steps", 0) + 1
        if state_mem["idle_steps"] > 12:
            if p["can_battle_phase"]:
                return {"action": "battle_phase"}
            return {"action": "end_phase"}
        if p["spsummons"]:
            return {"action": "spsummon", "index": 0}
        if p["summons"]:
            return {"action": "summon", "index": 0}
        if p["activatables"]:
            return {"action": "activate", "index": 0}
        if p["msets"]:
            return {"action": "mset", "index": 0}
        if p["ssets"]:
            return {"action": "sset", "index": 0}
        if p["can_battle_phase"]:
            return {"action": "battle_phase"}
        return {"action": "end_phase"}
    if ptype == "SelectBattleCmd":
        if p["attackers"]:
            return {"action": "attack", "index": 0}
        if p["activatables"]:
            return {"action": "activate", "index": 0}
        if p["can_main2"]:
            return {"action": "main2"}
        return {"action": "end_phase"}
    if ptype == "SelectChain":
        for ch in p["chains"]:
            if ch["forced"]:
                return {"index": ch["index"]}
        if p["chains"]:
            return {"index": 0}
        return {"pass_chain": True}
    if ptype in ("SelectEffectYn", "SelectYesNo"):
        return {"yes": True}
    if ptype == "SelectOption":
        return {"index": 0}
    if ptype == "SelectPosition":
        return {"position": p["options"][0]["position"]}
    if ptype == "SelectCard":
        mn = p["min"]
        if mn == 0 and p["cancelable"]:
            return {"cancel": True}
        return {"indices": list(range(min(mn, len(p["cards"]))))}
    if ptype == "SelectUnselect":
        if p["finishable"]:
            return {"finish": True}
        if p["selectable"]:
            return {"index": p["selectable"][0]["index"]}
        return {"cancel": True}
    if ptype == "SelectTribute":
        combos = p["sample_valid_combinations"]
        if combos:
            return {"indices": combos[0]}
        if p["cancelable"]:
            return {"cancel": True}
        return {"indices": list(range(min(p["max"], len(p["cards"]))))}
    if ptype == "SelectSum":
        combos = p["sample_valid_combinations"]
        if combos:
            return {"indices": combos[0]}
        raise RuntimeError(f"No valid SelectSum combo found: {p}")
    if ptype in ("SelectPlace", "SelectDisfield"):
        cnt = p["count"]
        return {"zone_indices": [z["zone_index"] for z in p["valid_zones"][:cnt]]}
    if ptype in ("SortCard", "SortChain"):
        return {"order": list(range(len(p["cards"])))}
    if ptype == "SelectCounter":
        rem = p["required_total"]
        counts = []
        for c in p["cards"]:
            take = min(rem, c["available"])
            counts.append(take)
            rem -= take
        return {"counts": counts}
    if ptype == "AnnounceRace":
        return {"races": [r["bit"] for r in p["available_races"][: p["count"]]]}
    if ptype == "AnnounceAttrib":
        return {"attributes": [a["bit"] for a in p["available_attributes"][: p["count"]]]}
    if ptype == "AnnounceCard":
        return {"card_id": p["sample_valid_cards"][0]["id"]}
    if ptype == "AnnounceNumber":
        return {"index": 0}
    raise RuntimeError(f"Unhandled prompt {ptype}")


def main():
    t0 = time.time()
    db = CardDatabase(YGO_DIR)
    db.load()
    print(f"Loaded {len(db.cards)} cards, {len(db.strings)} strings in {time.time() - t0:.2f}s")

    client = YgoProClient(db)
    snap = client.connect(
        host="s1.ygo233.com",
        port=233,
        player_name="PiTestBot",
        password="ai",
        deck_name_or_path="Blue Eyes",
        auto_ready=True,
        auto_start=True,
        timeout_sec=10.0,
    )

    last_ev = snap["latest_event_id"]
    if not snap["pending_prompt"] and snap["stage"] in ("lobby", "rps", "select_tp", "dueling"):
        snap = client.wait_for_prompt(timeout_sec=15.0, since_event_id=last_ev)

    step = 0
    mem = {}
    while step < 250 and snap["stage"] not in ("ended", "disconnected"):
        for ev in snap["events"]:
            print(f"  [ev {ev['id']}] {ev['kind']}: {ev['summary']}")
        last_ev = snap["latest_event_id"]
        if snap["last_error"]:
            print("  [ERROR]", snap["last_error"])

        p = snap["pending_prompt"]
        if not p:
            snap = client.wait_for_prompt(timeout_sec=20.0, since_event_id=last_ev)
            continue

        step += 1
        d = snap["duel"]
        print(f"[Step {step}] T{d['turn']} {d['turn_player']} {d['phase']} LP={d['lp']} | Hand={len(d['me']['hand'])} M={len(d['me']['monster_zone'])} OppM={len(d['opponent']['monster_zone'])} | Prompt={p['prompt_type']}")
        action = choose_heuristic_action(snap, mem)
        print(f"  -> Acting: {action}")
        snap = client.act(action, wait=True, timeout_sec=20.0)
        if snap["retry_count"] > 0:
            print("  !! RETRY COUNT:", snap["retry_count"])
            break

    for ev in snap["events"]:
        print(f"  [ev {ev['id']}] {ev['kind']}: {ev['summary']}")
    print("Final stage:", snap["stage"], "win_info:", snap["duel"]["win_info"], "retry_count:", snap["retry_count"])
    client.disconnect()


if __name__ == "__main__":
    main()

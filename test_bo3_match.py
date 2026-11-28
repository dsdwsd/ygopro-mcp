import json
import subprocess
import sys
import threading
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


class McpClient:
    def __init__(self, name: str):
        self.name = name
        self.proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve().parent / "mcp_server.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self._id = 0
        self._lock = threading.Lock()

    def rpc(self, method: str, params=None):
        with self._lock:
            self._id += 1
            rid = self._id
            msg = {"jsonrpc": "2.0", "id": rid, "method": method}
            if params is not None:
                msg["params"] = params
            self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
            if not line:
                err = self.proc.stderr.read()
                raise RuntimeError(f"[{self.name}] EOF on {method}. stderr={err}")
            return json.loads(line)

    def notify(self, method: str, params=None):
        with self._lock:
            msg = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                msg["params"] = params
            self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

    def call(self, tool_name: str, args: dict):
        resp = self.rpc("tools/call", {"name": tool_name, "arguments": args})
        res = resp["result"]
        txt = res["content"][0]["text"]
        if res.get("isError"):
            raise RuntimeError(f"[{self.name}] Tool {tool_name} error: {txt}")
        return json.loads(txt)

    def close(self):
        try:
            self.call("ygo_disconnect", {})
        except Exception:
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            pass


def smart_step_action(snap: dict) -> dict:
    p = snap["pending_prompt"]
    pt = p["prompt_type"]
    if pt == "SelectTp":
        return {"go_first": True}
    if pt == "SelectChain":
        for ch in p["chains"]:
            if ch["forced"]:
                return {"index": ch["index"]}
        return {"pass_chain": True}
    if pt == "SelectIdleCmd":
        if p["summons"]:
            return {"action": "summon", "index": 0}
        return {"action": "end_phase"}
    if pt == "SelectBattleCmd":
        if p["can_main2"]:
            return {"action": "main2"}
        return {"action": "end_phase"}
    if pt == "SelectPlace":
        return {"zone_indices": [p["valid_zones"][0]["zone_index"]]}
    if pt == "SelectPosition":
        return {"position": p["options"][0]["position"]}
    if pt in ("SelectEffectYn", "SelectYesNo"):
        return {"yes": False}
    if pt == "SelectOption":
        return {"index": 0}
    if pt == "SelectCard":
        if p["min"] == 0 and p["cancelable"]:
            return {"cancel": True}
        return {"indices": list(range(p["min"]))}
    if pt == "SelectUnselect":
        if p["finishable"] or p["cancelable"]:
            return {"finish": True}
        return {"index": 0}
    raise RuntimeError(f"Unexpected prompt in test: {p}")


def play_bot(
    bot: McpClient,
    player_name: str,
    password: str,
    delay_connect: float,
    results: dict,
    surrender_on_games: set[int],
    tp_choices: dict[int, bool],
):
    try:
        if delay_connect > 0:
            time.sleep(delay_connect)
        bot.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": player_name, "version": "1.0"}})
        bot.notify("notifications/initialized")

        snap = bot.call("ygo_connect", {
            "host": "s1.ygo233.com",
            "port": 233,
            "player_name": player_name,
            "password": password,
            "deck_name_or_path": "Blue Eyes",
            "auto_ready": True,
            "auto_start": True,
            "wait_for_duel": True,
            "timeout_sec": 20.0,
        })
        print(f"[{player_name}] Connected: stage={snap['stage']}, room_mode={snap['lobby']['room_mode']}, prompt={snap['pending_prompt']['prompt_type'] if snap['pending_prompt'] else None}")
        assert snap["lobby"]["room_mode"] == 1, f"Expected Match mode (1), got {snap['lobby']['room_mode']}"

        surrendered_games = set()
        side_events = []
        tp_events = []

        steps = 0
        while steps < 120 and snap["stage"] not in ("ended", "disconnected"):
            p = snap.get("pending_prompt")
            if not p:
                snap = bot.call("ygo_wait_for_prompt", {"timeout_sec": 20.0, "since_event_id": snap["latest_event_id"]})
                continue

            steps += 1
            pt = p["prompt_type"]
            assert pt != "SelectHand", "Expected auto_random_rps=True to handle SelectHand automatically!"
            gnum = snap["duel"]["match_score"]["game_number"]

            if pt == "SelectTp":
                next_game = gnum + 1
                go_first = tp_choices.get(next_game, True)
                tp_events.append({"before_game": next_game, "go_first": go_first, "instructions": p["instructions"]})
                print(f"[{player_name}] SelectTp (for Game {next_game}) -> go_first={go_first} | {p['instructions']}")
                snap = bot.call("ygo_act", {"action": {"go_first": go_first}, "wait": True, "timeout_sec": 20.0})
                continue

            if pt == "ChangeSide":
                cur_deck = p.get("current_deck")
                assert cur_deck and cur_deck["main_count"] == 40 and cur_deck["extra_count"] == 15 and cur_deck["side_count"] == 15
                seen_names = [c["name"] for c in p.get("opponent_seen_cards", [])]
                if player_name == "GeminiBotA" and gnum == 1:
                    # Flexibly swap by card name + count (2x 青眼白龙 out, 2x 灰流丽 in)
                    print(f"[{player_name}] ChangeSide G1 (opp seen={seen_names}) -> swap 2x 青眼白龙 <-> 2x 灰流丽 by name")
                    side_events.append({"after_game": gnum, "mode": "by_name_count", "opp_seen": seen_names})
                    snap = bot.call("ygo_act", {
                        "action": {"swaps": [{"out_name": "青眼白龙", "in_name": "灰流丽", "count": 2}]},
                        "wait": True,
                        "timeout_sec": 25.0,
                    })
                elif player_name == "GeminiBotA" and gnum == 2:
                    # Verify 灰流丽(14558127) is now in main deck! Then test swap_out / swap_in list syntax
                    main_by_id = {c["id"]: c["count"] for c in cur_deck["main"]}
                    assert main_by_id.get(14558127, 0) == 2, f"Expected 2x 灰流丽 in main deck, got {main_by_id}"
                    print(f"[{player_name}] ChangeSide G2 (opp seen={seen_names}) -> swap_out/swap_in [灰流丽]->[黑洞]")
                    side_events.append({"after_game": gnum, "mode": "swap_out_in", "opp_seen": seen_names})
                    snap = bot.call("ygo_act", {
                        "action": {"swap_out": ["灰流丽"], "swap_in": ["黑洞"]},
                        "wait": True,
                        "timeout_sec": 25.0,
                    })
                else:
                    print(f"[{player_name}] ChangeSide G{gnum} (opp seen={seen_names}) -> keep_deck")
                    side_events.append({"after_game": gnum, "mode": "keep_deck", "opp_seen": seen_names})
                    snap = bot.call("ygo_act", {"action": {"keep_deck": True}, "wait": True, "timeout_sec": 25.0})
                continue

            if gnum in surrender_on_games and gnum not in surrendered_games and snap["duel"]["turn"] >= 1:
                if pt == "SelectIdleCmd":
                    print(f"[{player_name}] Game {gnum} T{snap['duel']['turn']} is_first={snap['duel']['is_first']} -> surrendering!")
                    surrendered_games.add(gnum)
                    snap = bot.call("ygo_surrender", {"wait": True, "timeout_sec": 20.0})
                    assert snap["stage"] in ("side_decking", "ended")
                    continue

            act = smart_step_action(snap)
            print(f"[{player_name}] G{gnum} T{snap['duel']['turn']} {snap['duel']['phase']} (first={snap['duel']['is_first']}) {pt} -> {act}")
            snap = bot.call("ygo_act", {"action": act, "wait": True, "timeout_sec": 20.0})

        results[player_name] = {
            "stage": snap["stage"],
            "match_score": snap["duel"]["match_score"],
            "retry_count": snap["retry_count"],
            "side_events": side_events,
            "tp_events": tp_events,
            "last_error": snap["last_error"],
        }
        print(f"[{player_name}] FINISHED: {json.dumps(results[player_name], ensure_ascii=False)}")
    except Exception as exc:
        results[player_name] = {"error": repr(exc)}
        print(f"[{player_name}] ERROR: {exc}")


def main():
    bot_a = McpClient("GeminiBotA")
    bot_b = McpClient("GeminiBotB")
    results = {}

    # Random RPS at Game 1 -> whoever wins random RPS gets SelectTp(before_game=1)
    # G1: BotA surrenders -> BotA (loser of G1) MUST be the ONLY one to get SelectTp(before_game=2), picks go_first=False
    # G2: BotB surrenders -> BotB (loser of G2) MUST be the ONLY one to get SelectTp(before_game=3), picks go_first=True
    # G3: BotA surrenders -> BotB wins Match 2-1
    t_a = threading.Thread(
        target=play_bot,
        args=(bot_a, "GeminiBotA", "M#gemini", 0.0, results, {1, 3}, {1: True, 2: False}),
    )
    t_b = threading.Thread(
        target=play_bot,
        args=(bot_b, "GeminiBotB", "M#gemini", 0.6, results, {2}, {1: True, 3: True}),
    )

    t_a.start()
    t_b.start()
    t_a.join(timeout=90)
    t_b.join(timeout=90)

    bot_a.close()
    bot_b.close()

    print("\n=== SUMMARY ===")
    print(json.dumps(results, ensure_ascii=False, indent=2))
    assert "error" not in results["GeminiBotA"] and "error" not in results["GeminiBotB"]
    ra = results["GeminiBotA"]
    rb = results["GeminiBotB"]
    assert ra["stage"] == "ended" and rb["stage"] == "ended"
    assert ra["retry_count"] == 0 and rb["retry_count"] == 0
    assert ra["match_score"]["me"] == 1 and ra["match_score"]["opponent"] == 2
    assert rb["match_score"]["me"] == 2 and rb["match_score"]["opponent"] == 1
    assert len(ra["side_events"]) == 2 and len(rb["side_events"]) == 2

    # Verify BO3 turn-order rules:
    # Exactly 1 player got SelectTp before Game 1 (random RPS winner)
    g1_tp = [e for e in ra["tp_events"] if e["before_game"] == 1] + [e for e in rb["tp_events"] if e["before_game"] == 1]
    assert len(g1_tp) == 1, f"Expected exactly 1 G1 RPS winner, got {g1_tp}"
    # ONLY Game 1 loser (BotA) got SelectTp before Game 2
    assert [e["before_game"] for e in ra["tp_events"] if e["before_game"] > 1] == [2]
    # ONLY Game 2 loser (BotB) got SelectTp before Game 3
    assert [e["before_game"] for e in rb["tp_events"] if e["before_game"] > 1] == [3]
    print("[PASS] Random RPS + Flexible Agent Side-Decking + BO3 Loser-Only SelectTp verified!")


if __name__ == "__main__":
    main()

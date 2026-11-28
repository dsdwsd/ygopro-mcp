import json
import os
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp_server import YgoMcpServer
from test_ai_duel import choose_heuristic_action


def main() -> None:
    srv = YgoMcpServer()
    tool_names = [t["name"] for t in srv.tool_definitions()]
    print("Registered MCP tools (18):", tool_names)
    for req_tool in (
        "ygo_surrender",
        "ygo_list_replays",
        "ygo_parse_replay",
        "ygo_save_replay",
        "ygo_top_archetypes",
        "ygo_import_online_deck",
    ):
        assert req_tool in tool_names, f"Missing tool {req_tool}"

    # 1. Test YGOPRODeck Top Archetypes & Online Tournament Deck Import
    print("\n=== [1] Testing YGOPRODeck Top Archetypes & Deck Import ===")
    top_tcg = srv.call_tool("ygo_top_archetypes", {"format": "TCG", "timeframe": "Banlist", "limit": 5, "timeout_sec": 20.0})
    print(
        f"TCG Latest Banlist ({top_tcg['date_cutoff_start']}..{top_tcg['date_cutoff_end']}) "
        f"total={top_tcg['total_topping_decks']} top5="
        f"{[(a['archetype'], a['deck_count'], str(a['share_pct']) + '%') for a in top_tcg['archetypes']]}"
    )
    assert top_tcg["total_topping_decks"] > 0 and len(top_tcg["archetypes"]) > 0

    top_arch_name = top_tcg["archetypes"][0]["archetype"]
    arch_decks = srv.call_tool(
        "ygo_top_archetypes",
        {"format": "TCG", "timeframe": "Banlist", "archetype": top_arch_name, "limit": 3, "timeout_sec": 20.0},
    )
    print(f"Top decks for '{top_arch_name}':", [(d["deck_name"], d["placement"], d["pretty_url"]) for d in arch_decks["decks"]])
    assert len(arch_decks["decks"]) > 0

    tmp_online_name = "_test_imported_meta_deck"
    imported = srv.call_tool(
        "ygo_import_online_deck",
        {
            "deck_url_or_slug": arch_decks["decks"][0]["pretty_url"],
            "save_deck_name": tmp_online_name,
            "check_banlist": "2026.10",
            "timeout_sec": 20.0,
        },
    )
    print(
        f"Imported online deck '{imported['deck_title']}' -> Main={imported['main_count']}, "
        f"Extra={imported['extra_count']}, Side={imported['side_count']}, saved={imported.get('saved_ydk_path')}"
    )
    assert imported["main_count"] >= 40
    saved_ydk_file = Path(imported["saved_ydk_path"])
    assert saved_ydk_file.is_file()
    saved_ydk_file.unlink(missing_ok=True)

    # 2. Live 1-Turn Duel + Surrender + .yrp Replay Verification
    print("\n=== [2] Live 1-Turn Duel + Surrender + .yrp Replay Verification ===")
    srv.call_tool("ygo_configure", {"auto_select_tp": True, "auto_save_replay": True})
    snap = srv.call_tool(
        "ygo_connect",
        {
            "host": "s1.ygo233.com",
            "port": 233,
            "player_name": "PiReplayTester",
            "password": "ai",
            "deck_name_or_path": "Blue Eyes",
            "timeout_sec": 20.0,
        },
    )

    mem: dict = {}
    initial_turn = snap["duel"]["turn"] or 1
    played_actions = 0
    for step in range(25):
        p = snap.get("pending_prompt")
        if not p:
            snap = srv.call_tool("ygo_wait_for_prompt", {"timeout_sec": 12.0, "since_event_id": snap["latest_event_id"]})
            p = snap.get("pending_prompt")
            if not p:
                break

        d = snap["duel"]
        print(
            f"  [Step {step + 1}] Turn {d['turn']} ({d['turn_player']}) {d['phase']} "
            f"LP={d['lp']['me']}/{d['lp']['opponent']} Prompt={p['prompt_type']}"
        )

        # After completing Turn 1 (once Turn >= 2 is reached and we played at least 1 action), surrender!
        if d["turn"] > initial_turn and played_actions >= 1:
            print("  -> Turn 1 finished! Calling ygo_surrender(save_replay_name='demo_1turn_surrender')...")
            surr = srv.call_tool(
                "ygo_surrender",
                {"wait": True, "timeout_sec": 15.0, "save_replay_name": "demo_1turn_surrender"},
            )
            print(
                f"  -> Surrender result: surrendered={surr['surrendered']}, stage={surr['stage']}, "
                f"win_info={surr['duel']['win_info']}, saved_replay_path={surr.get('saved_replay_path')}"
            )
            assert surr["surrendered"] is True
            assert surr["stage"] == "ended"
            assert surr["last_replay"] is not None
            break

        # Play up to 3 actions on Turn 1, then go to End Phase so Turn 1 finishes cleanly
        if p["prompt_type"] == "SelectIdleCmd" and played_actions >= 3:
            act = {"action": "end_phase"}
        elif p["prompt_type"] == "SelectBattleCmd" and played_actions >= 3:
            act = {"action": "end_phase"}
        else:
            act = choose_heuristic_action(snap, mem)

        print(f"     Action: {act}")
        snap = srv.call_tool("ygo_act", {"action": act, "wait": True, "timeout_sec": 15.0})
        played_actions += 1
        assert snap["retry_count"] == 0, f"Unexpected MSG_RETRY: {snap['retry_count']}"

    srv.call_tool("ygo_disconnect", {})

    # 3. Inspect & Parse Captured .yrp Replay
    print("\n=== [3] Inspecting Saved .yrp Replay ===")
    replays_info = srv.call_tool("ygo_list_replays", {"limit": 5})
    print("Session replays count:", replays_info["session_replay_count"])
    print("Saved .yrp files:", [f["filename"] for f in replays_info["saved_files"]])
    assert replays_info["session_replay_count"] >= 1

    tmp_opp_deck = "_test_exported_ai_deck"
    parsed_yrp = srv.call_tool(
        "ygo_parse_replay",
        {
            "replay_name_or_path": "demo_1turn_surrender.yrp",
            "include_responses": True,
            "export_deck_player": 1,
            "save_deck_name": tmp_opp_deck,
        },
    )
    print("Parsed .yrp Header:", json.dumps(parsed_yrp["header"], ensure_ascii=False))
    print("Parsed .yrp Players:", parsed_yrp["players"])
    print("Parsed .yrp Duel Params:", parsed_yrp["params"])
    for d in parsed_yrp["decks"]:
        sample_cards = [f"{c['name']} x{c['count']}" for c in d["main"][:5]]
        print(
            f"  Deck[player {d['player_index']} '{d['player_name']}']: "
            f"Main={d['main_count']}, Extra={d['extra_count']} | Sample Main: {sample_cards}"
        )
    print(f"Recorded Responses ({parsed_yrp['response_count']}):", parsed_yrp["responses"])
    print("Exported Opponent Deck:", parsed_yrp["exported_deck"])

    exp_path = Path(parsed_yrp["exported_deck"]["saved_ydk_path"])
    assert exp_path.is_file()
    exp_path.unlink(missing_ok=True)
    print("\nALL REPLAY, SURRENDER & YGOPRODECK TESTS PASSED!")


if __name__ == "__main__":
    main()

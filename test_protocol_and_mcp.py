import json
import os
import struct
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ygopro_core import CardDatabase, DuelState, GameMessage, YgoProClient
from ygopro_core.duel_state import ChainItem
from ygopro_core.enums import SearchCode
from ygopro_core.protocol import parse_game_message

YGO_DIR = Path(os.environ.get("YGO_DATA_DIR") or (Path(__file__).resolve().parent / "data"))


def test_all_prompts_and_validators():
    db = CardDatabase(YGO_DIR)
    db.load()
    st = DuelState(db)

    # Simulate going 2nd (is_first = False) to test local_player mapping thoroughly!
    start_payload = struct.pack("<BBii4h", 1, 5, 8000, 8000, 40, 15, 40, 15)
    st.handle_game_message(GameMessage.START, parse_game_message(GameMessage.START, start_payload))
    assert not st.is_first
    assert st.local_player(1) == 0
    assert st.local_player(0) == 1

    # 1. SelectSum exact + dual level (val1=4, val2=8)
    must_cnt = 1
    can_cnt = 2
    sum_payload = (
        struct.pack("<BBiBB", 0, 1, 10, 1, 2)
        + struct.pack("<B", must_cnt)
        + struct.pack("<iBBBI", 89631139, 1, 4, 0, 4)  # must: val=4
        + struct.pack("<B", can_cnt)
        + struct.pack("<iBBBI", 14558127, 1, 2, 0, 3)  # can[0]: val=3
        + struct.pack("<iBBBI", 38517737, 1, 4, 1, 0x00060002)  # can[1]: val1=2, val2=6
    )
    st.handle_game_message(GameMessage.SELECT_SUM, parse_game_message(GameMessage.SELECT_SUM, sum_payload))
    p = st.pending_prompt
    assert p["prompt_type"] == "SelectSum"
    assert [1] in p["sample_valid_combinations"]  # 4 + 6 = 10
    kind, resp = st.build_and_validate_response({"indices": [1]})
    assert kind == "response" and resp == bytes([2, 0, 1])

    # 2. SelectSum overflow minimal check
    sum_ov = (
        struct.pack("<BBiBB", 1, 1, 7, 1, 3)
        + struct.pack("<B", 0)
        + struct.pack("<B", 3)
        + struct.pack("<iBBBI", 1, 1, 2, 0, 4)
        + struct.pack("<iBBBI", 2, 1, 2, 1, 4)
        + struct.pack("<iBBBI", 3, 1, 2, 2, 3)
    )
    st.handle_game_message(GameMessage.SELECT_SUM, parse_game_message(GameMessage.SELECT_SUM, sum_ov))
    # [0, 1] -> 4+4=8 >= 7 (minimal). [0, 1, 2] -> NOT minimal!
    assert [0, 1] in st.pending_prompt["sample_valid_combinations"]
    assert [0, 1, 2] not in st.pending_prompt["sample_valid_combinations"]

    # 3. SelectPlace with is_first=False (raw_player=1, MZ0 and MZ2 available -> inverted mask)
    avail = (1 << 0) | (1 << 2)
    inv_mask = (~avail) & 0xFFFFFFFF
    place_payload = struct.pack("<BBI", 1, 1, inv_mask)
    st.handle_game_message(GameMessage.SELECT_PLACE, parse_game_message(GameMessage.SELECT_PLACE, place_payload))
    zones = st.pending_prompt["valid_zones"]
    assert len(zones) == 2
    assert zones[0]["owner"] == "me" and zones[0]["sequence"] == 0
    kind, resp = st.build_and_validate_response({"zone_indices": [1]})
    assert resp == bytes([1, 4, 2])

    # 4. SelectCounter (both 1-byte and 2-byte modes, incl. 7-card length collision test)
    cnt_cards = b"".join(struct.pack("<iBBBB", 1000 + i, 1, 4, i, 2) for i in range(7))
    cnt_payload = struct.pack("<BHBB", 1, 0x1, 3, 7) + cnt_cards
    parsed_cnt = parse_game_message(GameMessage.SELECT_COUNTER, cnt_payload)
    assert len(parsed_cnt["cards"]) == 7 and parsed_cnt["required"] == 3
    st.handle_game_message(GameMessage.SELECT_COUNTER, parsed_cnt)
    kind, resp = st.build_and_validate_response({"counts": [2, 1, 0, 0, 0, 0, 0]})
    assert len(resp) == 14

    # 5. SelectChain (forced vs optional)
    ch_payload = (
        struct.pack("<BBBii", 1, 1, 0, 0, 0)
        + struct.pack("<BBiBBBBi", 0, 1, 14558127, 1, 2, 0, 1, 0)
    )
    st.handle_game_message(GameMessage.SELECT_CHAIN, parse_game_message(GameMessage.SELECT_CHAIN, ch_payload))
    assert st.pending_prompt["has_forced"] is True
    try:
        st.build_and_validate_response({"pass_chain": True})
        raise AssertionError("Should have rejected passing a forced chain")
    except ValueError:
        pass
    kind, resp = st.build_and_validate_response({"index": 0})
    assert resp == struct.pack("<i", 0)

    # 6. AnnounceCard RPN filter (e.g. Spell + Quick-Play: TYPE & (2 | 0x10000) or ISTYPE(0x10000))
    opcodes = [0x10000, int(SearchCode.OPCODE_ISTYPE)]
    ac_payload = struct.pack("<BB", 1, len(opcodes)) + b"".join(struct.pack("<i", o) for o in opcodes)
    st.handle_game_message(GameMessage.ANNOUNCE_CARD, parse_game_message(GameMessage.ANNOUNCE_CARD, ac_payload))
    samples = st.pending_prompt["sample_valid_cards"]
    assert len(samples) > 0
    cid = samples[0]["id"]
    kind, resp = st.build_and_validate_response({"card_id": cid})
    assert resp == struct.pack("<I", cid)

    # 7. AnnounceRace / AnnounceAttrib / AnnounceNumber / SortCard
    st.handle_game_message(GameMessage.ANNOUNCE_RACE, parse_game_message(GameMessage.ANNOUNCE_RACE, struct.pack("<BBI", 1, 1, 0x2000)))  # Dragon
    _, resp = st.build_and_validate_response({"races": ["Dragon"]})
    assert resp == struct.pack("<I", 0x2000)

    st.handle_game_message(GameMessage.ANNOUNCE_ATTRIB, parse_game_message(GameMessage.ANNOUNCE_ATTRIB, struct.pack("<BBI", 1, 1, 0x10)))  # LIGHT
    _, resp = st.build_and_validate_response({"attributes": ["LIGHT"]})
    assert resp == struct.pack("<I", 0x10)

    st.handle_game_message(GameMessage.ANNOUNCE_NUMBER, parse_game_message(GameMessage.ANNOUNCE_NUMBER, struct.pack("<BBII", 1, 2, 4, 8)))
    _, resp = st.build_and_validate_response({"number": 8})
    assert resp == struct.pack("<i", 1)

    st.handle_game_message(GameMessage.SORT_CARD, parse_game_message(GameMessage.SORT_CARD, struct.pack("<BB", 1, 3) + b"".join(struct.pack("<iBBB", 100 + i, 1, 1, i) for i in range(3))))
    _, resp = st.build_and_validate_response({"order": [2, 0, 1]})
    assert resp == bytes([2, 0, 1])

    # 8. SelectPlace column warning when Infinite Impermanence is set in ST2
    move_raw = struct.pack("<IBBBBBBBBI", 10045474, 1, 0x01, 0, 0, 1, 0x08, 2, 0xA, 0)
    st.handle_game_message(GameMessage.MOVE, parse_game_message(GameMessage.MOVE, move_raw))
    st.handle_game_message(GameMessage.SELECT_PLACE, parse_game_message(GameMessage.SELECT_PLACE, struct.pack("<BBI", 1, 1, 0)))
    p_place = st.pending_prompt
    assert p_place and p_place["prompt_type"] == "SelectPlace"
    mz2 = next(z for z in p_place["valid_zones"] if z["sequence"] == 2 and z["location"] == 4)
    assert mz2.get("same_column_spell") == "无限泡影"
    assert "Infinite Impermanence" in p_place["instructions"]
    st.pending_prompt = None

    # 9. Banlist check_deck on built-in Blue Eyes & synthetic illegal deck
    assert len(db.list_banlists()) >= 1
    chk_ok = db.check_deck("Blue Eyes")
    assert chk_ok["ok"] is True and chk_ok["counts"]["main"] == 40
    chk_bad = db.check_deck(deck_dict={"main": [89631139] * 4 + [14558127] * 36, "extra": [], "side": []})
    assert chk_bad["ok"] is False and any(v["reason"] == "banlist_limit" for v in chk_bad["violations"])

    # 10. act_batch mismatch & opponent-chain interruption safety
    cli = YgoProClient(db)
    cli.state.connected = True
    cli.state.stage = "dueling"
    cli.state.pending_prompt = p_place
    res_mis = cli.act_batch([{"yes": True}], wait_after=False)
    assert res_mis["batch_status"] == "stopped_on_mismatch" and res_mis["batch_executed"] == 0
    cli.state.chains = [ChainItem(chain_index=1, controller=1, location=2, sequence=0, code=14558127, name="灰流丽", desc="")]
    cli.state.pending_prompt = {"prompt_type": "SelectChain", "has_forced": False, "can_pass": True, "chains": []}
    res_int = cli.act_batch([{"action": "battle_phase"}], stop_on_opponent_chain=True, wait_after=False)
    assert res_int["batch_status"] == "interrupted_by_opponent_chain" and res_int["batch_executed"] == 0

    print("[PASS] All prompt decoders, validators, column warnings, banlist & batch checks passed!")


def test_mcp_stdio_live_ai():
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve().parent / "mcp_server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )

    def rpc(rid, method, params=None):
        msg = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        assert line, f"No response for {method}"
        return json.loads(line)

    try:
        r1 = rpc(1, "initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}})
        assert r1["result"]["serverInfo"]["name"] == "ygopro2-mcp"

        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()

        r2 = rpc(2, "tools/list")
        names = [t["name"] for t in r2["result"]["tools"]]
        assert "ygo_connect" in names and "ygo_act" in names and "ygo_act_batch" in names and "ygo_check_deck" in names and "ygo_get_state" in names
        print(f"[PASS] MCP tools/list returned {len(names)} tools: {names}")

        r3 = rpc(3, "tools/call", {"name": "ygo_list_decks", "arguments": {}})
        decks = json.loads(r3["result"]["content"][0]["text"])["decks"]
        assert "Blue Eyes" in decks
        print(f"[PASS] ygo_list_decks found {len(decks)} decks")

        r3b = rpc(301, "tools/call", {"name": "ygo_check_deck", "arguments": {"deck_name_or_path": "Blue Eyes"}})
        chk = json.loads(r3b["result"]["content"][0]["text"])
        assert chk["ok"] is True
        print(f"[PASS] ygo_check_deck validated Blue Eyes under {chk.get('banlist')}")

        r4 = rpc(4, "tools/call", {"name": "ygo_search_cards", "arguments": {"query": "青眼白龙", "limit": 5}})
        cards = json.loads(r4["result"]["content"][0]["text"])["cards"]
        assert any(c["id"] == 89631139 for c in cards)
        print(f"[PASS] ygo_search_cards found 青眼白龙 (89631139)")

        # Connect via MCP to s1.ygo233.com:233 password='ai'
        r5 = rpc(5, "tools/call", {
            "name": "ygo_connect",
            "arguments": {
                "host": "s1.ygo233.com",
                "port": 233,
                "player_name": "PiMcpBot",
                "password": "ai",
                "deck_name_or_path": "Blue Eyes",
                "wait_for_duel": True,
                "timeout_sec": 15.0,
            },
        })
        snap = json.loads(r5["result"]["content"][0]["text"])
        assert snap["connected"] and snap["pending_prompt"] is not None
        print(f"[PASS] MCP ygo_connect (auto_random_rps=True) reached prompt: {snap['pending_prompt']['prompt_type']}")

        # If we won random RPS -> SelectTp; if AI won random RPS -> SelectChain/SelectIdleCmd
        steps = 0
        while steps < 10 and snap["stage"] in ("rps", "select_tp", "dueling"):
            p = snap["pending_prompt"]
            if not p:
                break
            pt = p["prompt_type"]
            assert pt != "SelectHand", "auto_random_rps=True should handle SelectHand automatically"
            if pt == "SelectTp":
                act = {"go_first": True}
            elif pt == "SelectChain":
                act = {"pass_chain": True}
            elif pt == "SelectIdleCmd":
                print(f"[PASS] MCP reached Turn {snap['duel']['turn']} {snap['duel']['phase']}! Hand={[c['name'] for c in snap['duel']['me']['hand']]}")
                break
            else:
                break
            steps += 1
            resp = rpc(10 + steps, "tools/call", {"name": "ygo_act", "arguments": {"action": act, "wait": True, "timeout_sec": 15.0}})
            snap = json.loads(resp["result"]["content"][0]["text"])

        r_disc = rpc(99, "tools/call", {"name": "ygo_disconnect", "arguments": {}})
        assert json.loads(r_disc["result"]["content"][0]["text"])["ok"] is True
        print("[PASS] MCP live AI duel session & disconnect succeeded!")
    finally:
        proc.terminate()
        proc.wait(timeout=5)


if __name__ == "__main__":
    test_all_prompts_and_validators()
    test_mcp_stdio_live_ai()

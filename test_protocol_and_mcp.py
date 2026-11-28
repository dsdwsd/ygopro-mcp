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

    # 11. compact_state snapshot & wait_for_prompt event cursor checks
    from ygopro_core.duel_state import DuelCard
    from ygopro_core.enums import CardLocation
    cli2 = YgoProClient(db)
    cli2.state.connected = True
    cli2.state.stage = "dueling"
    cli2.state.cards = [
        DuelCard(controller=0, location=CardLocation.HAND, sequence=0, position=0x2, code=89631139),
        DuelCard(controller=0, location=CardLocation.GRAVE, sequence=0, position=0x1, code=14558127, disabled=True),
        DuelCard(controller=0, location=CardLocation.EXTRA, sequence=0, position=0x2, code=69248256),
        DuelCard(controller=1, location=CardLocation.GRAVE, sequence=0, position=0x1, code=23434538),
    ]
    cli2.state.add_event("draw", "me drew 1")
    cli2.state.add_event("move", "graveyard check")
    full_snap = cli2.get_state(since_event_id=0, compact=False)
    cmp_snap = cli2.get_state(since_event_id=0, compact=True)
    assert cmp_snap.get("compact") is True
    assert "controller" in full_snap["duel"]["me"]["grave"][0]
    assert "controller" not in cmp_snap["duel"]["me"]["grave"][0]
    assert cmp_snap["duel"]["me"]["grave"][0]["name"] and cmp_snap["duel"]["me"]["grave"][0]["disabled"] is True
    assert cmp_snap["duel"]["me"]["grave"][0]["attr"] == ["FIRE"] and cmp_snap["duel"]["me"]["grave"][0]["race"] == ["Zombie"]
    assert len(json.dumps(cmp_snap, ensure_ascii=False)) < len(json.dumps(full_snap, ensure_ascii=False))

    cfg = cli2.configure(compact_state=True)
    assert cfg["compact_state"] is True
    cli2.state.pending_prompt = {"prompt_type": "SelectIdleCmd", "summons": [], "spsummons": [], "pos_changes": [], "msets": [], "ssets": [], "activatables": []}
    s1 = cli2.wait_for_prompt(timeout_sec=0.2)
    assert s1.get("compact") is True and len(s1["events"]) == 0  # already consumed by cmp_snap cursor
    s1_all = cli2.wait_for_prompt(timeout_sec=0.2, since_event_id=0)
    assert len(s1_all["events"]) == 2
    cli2.state.add_event("draw", "turn 2 drew 1")
    s2 = cli2.wait_for_prompt(timeout_sec=0.2)  # since_event_id=None -> incremental from cursor!
    assert len(s2["events"]) == 1 and s2["events"][0]["summary"] == "turn 2 drew 1"

    # 12. Lingering / delayed / card_applied / player_hints persistence checks
    from ygopro_core.protocol import GPS
    cli3 = YgoProClient(db)
    cli3.state.connected = True
    cli3.state.stage = "dueling"
    cli3.state.is_first = True
    cli3.state.turn = 2
    cli3.state.turn_player = 1  # opponent turn

    # a) PLAYER_HINT add & remove (e.g. lingering restriction)
    cli3.state.handle_game_message(GameMessage.PLAYER_HINT, {"player": 0, "hint_type": 6, "data": 123456})
    # b) CARD_HINT on opponent Link monster (e.g. I:P Masquerena protection) & CARD_TARGET
    ip_target = DuelCard(controller=1, location=CardLocation.MONSTER_ZONE, sequence=2, position=0x1, code=29301450)
    cli3.state.cards = [ip_target]
    cli3.state.handle_game_message(GameMessage.CARD_HINT, {
        "gps": GPS(controller=1, location=CardLocation.MONSTER_ZONE, sequence=2, position=0x1),
        "hint_type": 2,
        "data": 65741786,  # I:P Masquerena
    })
    # c) Mirrorjade (44146295) leaves field and resolves in Grave -> expires at end of Turn 2
    cli3.state.handle_game_message(GameMessage.CHAINING, {
        "code": 44146295, "chain_player": 1, "chain_loc": CardLocation.GRAVE, "chain_seq": 0, "desc": 0,
        "gps": GPS(controller=1, location=CardLocation.GRAVE, sequence=0, position=0),
    })
    cli3.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli3.state.handle_game_message(GameMessage.CHAIN_END, {})
    # d) Dominus / Tenkyu-style card (70088809 调和之天救龙) resolves on Turn 2 by me (0) -> "直到下次的自己回合的结束时" -> Turn 3
    cli3.state.handle_game_message(GameMessage.CHAINING, {
        "code": 70088809, "chain_player": 0, "chain_loc": CardLocation.HAND, "chain_seq": 0, "desc": 0,
        "gps": GPS(controller=0, location=CardLocation.HAND, sequence=0, position=0),
    })
    cli3.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli3.state.handle_game_message(GameMessage.CHAIN_END, {})
    # e) Paradise of the Sacred Beasts (65861210 三幻魔的失乐园) resolves -> lingering spell/trap immunity
    cli3.state.handle_game_message(GameMessage.CHAINING, {
        "code": 65861210, "chain_player": 1, "chain_loc": CardLocation.SZONE if hasattr(CardLocation, "SZONE") else CardLocation.SPELL_ZONE, "chain_seq": 5, "desc": 0,
        "gps": GPS(controller=1, location=CardLocation.SPELL_ZONE, sequence=5, position=0x1),
    })
    cli3.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli3.state.handle_game_message(GameMessage.CHAIN_END, {})

    snap_t2 = cli3.get_state(since_event_id=0, compact=True)
    le2 = snap_t2["duel"]["lingering_effects"]
    assert "me" in le2["player_hints"]
    assert any("I：P" in str(x) or "65741786" in str(x) or "百变莱娜" in str(x) for x in le2["card_applied"])
    names_t2 = [r["name"] for r in le2["resolved_lingering"]]
    assert "冰剑龙 幻冰龙" in names_t2 and "调和之天救龙" in names_t2 and "三幻魔的失乐园" in names_t2

    # Advance to Turn 3 (me): Mirrorjade's Turn 2 End Phase effect (unless ② next-turn clause) and Tenkyu (expire_turn=3)
    cli3.state.handle_game_message(GameMessage.NEW_TURN, {"player": 0})
    snap_t3 = cli3.get_state(since_event_id=0, compact=True)
    names_t3 = [r["name"] for r in snap_t3["duel"]["lingering_effects"]["resolved_lingering"]]
    assert "调和之天救龙" in names_t3 and "三幻魔的失乐园" in names_t3

    # Advance to Turn 4 (opponent): 调和之天救龙 (expired at end of Turn 3) is pruned!
    cli3.state.handle_game_message(GameMessage.NEW_TURN, {"player": 1})
    snap_t4 = cli3.get_state(since_event_id=0, compact=True)
    names_t4 = [r["name"] for r in snap_t4["duel"]["lingering_effects"]["resolved_lingering"]]
    assert "调和之天救龙" not in names_t4

    # f) Permanent duel-long restrictions: 圣王的粉碎 (97045737) from Hand, 灵王的波动 (40366667) from SZone (no rest-of-duel lock!), 撕裂时间的魔瞳 (19403423)
    cli3.state.handle_game_message(GameMessage.CHAINING, {
        "code": 97045737, "chain_player": 0, "chain_loc": CardLocation.HAND, "chain_seq": 0, "desc": 0,
        "gps": GPS(controller=0, location=CardLocation.HAND, sequence=0, position=0),
    })
    cli3.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli3.state.handle_game_message(GameMessage.CHAIN_END, {})
    cli3.state.handle_game_message(GameMessage.CHAINING, {
        "code": 40366667, "chain_player": 0, "chain_loc": CardLocation.SPELL_ZONE, "chain_seq": 1, "desc": 0,
        "gps": GPS(controller=0, location=CardLocation.SPELL_ZONE, sequence=1, position=0x1),
    })
    cli3.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli3.state.handle_game_message(GameMessage.CHAIN_END, {})
    cli3.state.handle_game_message(GameMessage.CHAINING, {
        "code": 19403423, "chain_player": 1, "chain_loc": CardLocation.SPELL_ZONE, "chain_seq": 2, "desc": 0,
        "gps": GPS(controller=1, location=CardLocation.SPELL_ZONE, sequence=2, position=0x1),
    })
    cli3.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli3.state.handle_game_message(GameMessage.CHAIN_END, {})

    for _ in range(6):
        cli3.state.handle_game_message(GameMessage.NEW_TURN, {"player": 0})
    # g) Once-per-duel effect: 拯救的桥梁 (5611760)
    cli3.state.handle_game_message(GameMessage.CHAINING, {
        "code": 5611760, "chain_player": 0, "chain_loc": CardLocation.GRAVE, "chain_seq": 0, "desc": 0,
        "gps": GPS(controller=0, location=CardLocation.GRAVE, sequence=0, position=0),
    })
    cli3.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli3.state.handle_game_message(GameMessage.CHAIN_END, {})
    for _ in range(3):
        cli3.state.handle_game_message(GameMessage.NEW_TURN, {"player": 1})
    snap_t10 = cli3.get_state(since_event_id=0, compact=True)
    res_t10 = snap_t10["duel"]["lingering_effects"]["resolved_lingering"]
    names_t10 = [r["name"] for r in res_t10]
    assert "圣王的粉碎" in names_t10 and "撕裂时间的魔瞳" in names_t10 and "拯救的桥梁" in names_t10
    assert "灵王的波动" not in names_t10  # activated from SZone, so no rest-of-duel lock!
    morganite = next(r for r in res_t10 if r["name"] == "撕裂时间的魔瞳")
    assert morganite["duration"] == "rest_of_duel" and "通常抽卡变成2张" in morganite["clause"]
    bridge = next(r for r in res_t10 if r["name"] == "拯救的桥梁")
    assert bridge["duration"] == "once_per_duel" and "在决斗中各能适用1次" in bridge["clause"]

    # h) Miscellaneousaurus (38572779): Hand ① -> until_phase_end (expires on BattleStart); Grave ② -> until_turn_end (persists in BattleStart)
    cli3.state.lingering_records.clear()
    cli3.state.phase = 0x04  # Main1
    cli3.state.handle_game_message(GameMessage.CHAINING, {
        "code": 38572779, "chain_player": 0, "chain_loc": CardLocation.HAND, "chain_seq": 0, "desc": 0,
        "gps": GPS(controller=0, location=CardLocation.HAND, sequence=0, position=0),
    })
    cli3.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli3.state.handle_game_message(GameMessage.CHAIN_END, {})
    assert cli3.state.lingering_records[0]["duration"] == "until_phase_end"
    assert "结束阶段破坏" not in cli3.state.lingering_records[0]["clause"]

    cli3.state.handle_game_message(GameMessage.CHAINING, {
        "code": 38572779, "chain_player": 0, "chain_loc": CardLocation.GRAVE, "chain_seq": 0, "desc": 0,
        "gps": GPS(controller=0, location=CardLocation.GRAVE, sequence=0, position=0),
    })
    cli3.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli3.state.handle_game_message(GameMessage.CHAIN_END, {})
    cli3.state.handle_game_message(GameMessage.NEW_PHASE, {"phase": 0x08})  # BattleStart
    assert len(cli3.state.lingering_records) == 1 and cli3.state.lingering_records[0]["duration"] == "until_turn_end"
    assert "结束阶段破坏" in cli3.state.lingering_records[0]["clause"]

    # i) Temporary banish & End-Phase return tracking:
    #    S:P Little Knight (targets 2 monsters), Cosmic Blazar Dragon (cost banish even if negated),
    #    Shooting Quasar / Stardust Sifr / Majestic Star (40939228), W:P, Knight's Shield (40155014),
    #    and Sea Stealth Attack (19089195, non-targeting cost banish of a WATER monster)
    cli4 = YgoProClient(db)
    cli4.state.connected = True
    cli4.state.stage = "dueling"
    cli4.state.turn = 2
    sp = DuelCard(controller=1, location=CardLocation.MONSTER_ZONE, sequence=1, position=0x1, code=29301450)
    moye = DuelCard(controller=0, location=CardLocation.MONSTER_ZONE, sequence=0, position=0x1, code=20001443)
    blazar = DuelCard(controller=0, location=CardLocation.MONSTER_ZONE, sequence=2, position=0x1, code=21123811)
    levi = DuelCard(controller=0, location=CardLocation.MONSTER_ZONE, sequence=3, position=0x1, code=23931679)
    cli4.state.cards = [sp, moye, blazar, levi]

    # 1. S:P targets opponent S:P and me Moye -> solved -> moved to Removed -> later returns
    cli4.state.handle_game_message(GameMessage.CHAINING, {
        "code": 29301450, "chain_player": 1, "chain_loc": CardLocation.MONSTER_ZONE, "chain_seq": 1, "desc": 0,
        "gps": GPS(1, CardLocation.MONSTER_ZONE, 1, 0x1),
    })
    cli4.state.handle_game_message(GameMessage.BECOME_TARGET, {
        "targets": [GPS(1, CardLocation.MONSTER_ZONE, 1, 0x1), GPS(0, CardLocation.MONSTER_ZONE, 0, 0x1)],
    })
    cli4.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli4.state.handle_game_message(GameMessage.CHAIN_END, {})

    # 2. Cosmic Blazar Dragon pays cost (MOVE MonsterZone -> Removed), then gets CHAIN_NEGATED!
    cli4.state.handle_game_message(GameMessage.MOVE, {
        "code": 21123811,
        "from_gps": GPS(0, CardLocation.MONSTER_ZONE, 2, 0x1),
        "to_gps": GPS(0, CardLocation.REMOVED, 0, 0x1),
    })
    cli4.state.handle_game_message(GameMessage.CHAINING, {
        "code": 21123811, "chain_player": 0, "chain_loc": CardLocation.MONSTER_ZONE, "chain_seq": 2, "desc": 0,
        "gps": GPS(0, CardLocation.MONSTER_ZONE, 2, 0x1),
    })
    cli4.state.handle_game_message(GameMessage.CHAIN_NEGATED, {"chain_index": 1})
    cli4.state.handle_game_message(GameMessage.CHAIN_END, {})

    # 3. Sea Stealth Attack (19089195) pays non-targeting cost by banishing Leviathan (23931679)
    cli4.state.handle_game_message(GameMessage.MOVE, {
        "code": 23931679,
        "from_gps": GPS(0, CardLocation.MONSTER_ZONE, 3, 0x1),
        "to_gps": GPS(0, CardLocation.REMOVED, 1, 0x1),
    })
    cli4.state.handle_game_message(GameMessage.CHAINING, {
        "code": 19089195, "chain_player": 0, "chain_loc": CardLocation.SPELL_ZONE, "chain_seq": 0, "desc": 0,
        "gps": GPS(0, CardLocation.SPELL_ZONE, 0, 0x1),
    })
    cli4.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli4.state.handle_game_message(GameMessage.CHAIN_END, {})

    # 4. Shooting Majestic Star (40939228) & W:P (4993187)
    for cid in (40939228, 4993187):
        cli4.state.handle_game_message(GameMessage.CHAINING, {
            "code": cid, "chain_player": 1, "chain_loc": CardLocation.MONSTER_ZONE, "chain_seq": 4, "desc": 0,
            "gps": GPS(1, CardLocation.MONSTER_ZONE, 4, 0x1),
        })
        cli4.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
        cli4.state.handle_game_message(GameMessage.CHAIN_END, {})

    res4 = cli4.get_state(since_event_id=0, compact=True)["duel"]["lingering_effects"]["resolved_lingering"]
    by_name4 = {r["name"]: r for r in res4}
    assert "S：P小夜骑士" in by_name4 and len(by_name4["S：P小夜骑士"]["targets"]) == 2
    assert "宇宙耀变龙" in by_name4 and by_name4["宇宙耀变龙"].get("cost_temp_banish_despite_negate") is True
    assert "潜海奇袭" in by_name4 and any("海龙神-利维坦" in t for t in by_name4["潜海奇袭"]["targets"])
    assert "流天救世星龙" in by_name4 and "W：P变幻舞夜" in by_name4

    # When Blazar returns from Removed -> MonsterZone, its temp-banish marker clears automatically
    cli4.state.handle_game_message(GameMessage.MOVE, {
        "code": 21123811,
        "from_gps": GPS(0, CardLocation.REMOVED, 0, 0x1),
        "to_gps": GPS(0, CardLocation.MONSTER_ZONE, 2, 0x1),
    })
    res4_after = cli4.get_state(since_event_id=0, compact=True)["duel"]["lingering_effects"]["resolved_lingering"]
    assert all(r["name"] != "宇宙耀变龙" for r in res4_after)

    # j) Delayed End-Phase triggers upon entering Grave/Removed (e.g. 太古的白石 71039903, 异次元侦察机 3773196)
    cli4.state.handle_game_message(GameMessage.MOVE, {
        "code": 71039903,
        "from_gps": GPS(0, CardLocation.HAND, 0, 0x2),
        "to_gps": GPS(0, CardLocation.GRAVE, 0, 0x1),
    })
    cli4.state.handle_game_message(GameMessage.MOVE, {
        "code": 3773196,
        "from_gps": GPS(1, CardLocation.MONSTER_ZONE, 0, 0x1),
        "to_gps": GPS(1, CardLocation.REMOVED, 0, 0x1),
    })
    res4_delayed = cli4.get_state(since_event_id=0, compact=True)["duel"]["lingering_effects"]["resolved_lingering"]
    assert any(r["name"] == "太古的白石" and r.get("trigger_on_move") for r in res4_delayed)
    assert any(r["name"] == "异次元的侦察机" and r.get("trigger_on_move") for r in res4_delayed)
    # If 太古的白石 is banished from Grave before End Phase, its pending grave-trigger clears
    cli4.state.handle_game_message(GameMessage.MOVE, {
        "code": 71039903,
        "from_gps": GPS(0, CardLocation.GRAVE, 0, 0x1),
        "to_gps": GPS(0, CardLocation.REMOVED, 2, 0x1),
    })
    res4_after_dd = cli4.get_state(since_event_id=0, compact=True)["duel"]["lingering_effects"]["resolved_lingering"]
    assert all(r["name"] != "太古的白石" for r in res4_after_dd)

    # k) Delayed/conditional return-to-hand in Grave/Removed:
    #    赫之圣女 卡尔特西娅 (95515789), 白之圣女 艾克莉西娅 (55273560),
    #    随风旅鸟×知更鸟 (18940725 in Removed), 不可见之手 诱招天手 (18321034 in Grave)
    cli4.state.cards.extend([
        DuelCard(controller=0, location=CardLocation.GRAVE, sequence=1, position=0x1, code=95515789),
        DuelCard(controller=0, location=CardLocation.GRAVE, sequence=2, position=0x1, code=55273560),
        DuelCard(controller=1, location=CardLocation.REMOVED, sequence=1, position=0x1, code=18940725),
        DuelCard(controller=1, location=CardLocation.GRAVE, sequence=0, position=0x1, code=18321034),
    ])
    gr_before = cli4.get_state(since_event_id=0, compact=True)["duel"]["lingering_effects"]["grave_removed_triggers"]
    gr_names = {x["name"]: x for x in gr_before}
    assert "赫之圣女 卡尔特西娅" in gr_names and "ready_this_end_phase" not in gr_names["赫之圣女 卡尔特西娅"]
    assert "白之圣女 艾克莉西娅" in gr_names and "随风旅鸟×知更鸟" in gr_names and "不可见之手 诱招天手" in gr_names
    # Send a Fusion monster (冰剑龙 44146295) to controller 0's Grave -> ready_this_end_phase becomes True!
    cli4.state.handle_game_message(GameMessage.MOVE, {
        "code": 44146295,
        "from_gps": GPS(0, CardLocation.MONSTER_ZONE, 4, 0x1),
        "to_gps": GPS(0, CardLocation.GRAVE, 3, 0x1),
    })
    gr_ready = cli4.get_state(since_event_id=0, compact=True)["duel"]["lingering_effects"]["grave_removed_triggers"]
    assert next(x for x in gr_ready if x["name"] == "赫之圣女 卡尔特西娅").get("ready_this_end_phase") is True
    assert next(x for x in gr_ready if x["name"] == "白之圣女 艾克莉西娅").get("ready_this_end_phase") is True
    # Next turn clears fusion_to_grave_this_turn
    cli4.state.handle_game_message(GameMessage.NEW_TURN, {"player": 1})
    gr_next = cli4.get_state(since_event_id=0, compact=True)["duel"]["lingering_effects"]["grave_removed_triggers"]
    assert "ready_this_end_phase" not in next(x for x in gr_next if x["name"] == "赫之圣女 卡尔特西娅")

    # l) Multi-turn Nth-phase & skip-turn/draw/battle effects:
    #    封印之黄金柜 (75500286), 死者供奉 (19230407), 时之封印 (35316708), 鲁莽的贪婪 (37576645), 深渊死球 (60202749)
    cli5 = YgoProClient(db)
    cli5.state.connected = True
    cli5.state.stage = "dueling"
    cli5.state.turn = 2
    cli5.state.turn_player = 0
    for cid in (75500286, 19230407, 35316708, 37576645, 60202749):
        cli5.state.handle_game_message(GameMessage.CHAINING, {
            "code": cid, "chain_player": 0, "chain_loc": CardLocation.SPELL_ZONE, "chain_seq": 0, "desc": 0,
            "gps": GPS(0, CardLocation.SPELL_ZONE, 0, 0x1),
        })
        cli5.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
        cli5.state.handle_game_message(GameMessage.CHAIN_END, {})
    r5 = {r["code"]: r for r in cli5.get_state(since_event_id=0, compact=True)["duel"]["lingering_effects"]["resolved_lingering"]}
    assert r5[75500286]["expire_turn"] == 6 and r5[37576645]["expire_turn"] == 6
    assert r5[19230407]["expire_turn"] == 4 and r5[35316708]["expire_turn"] == 3 and r5[60202749]["expire_turn"] == 3

    # m) Turn counters (Nibiru summon count, Triple Tactics monster-effect count), used_this_turn,
    #    declared HINT attachment (e.g. Dimensional Barrier declaring Synchro), and "发动的回合" locks
    cli5.state.handle_game_message(GameMessage.NEW_TURN, {"player": 1})
    for seq in range(5):
        cli5.state.handle_game_message(GameMessage.SPSUMMONING, {
            "code": 20001443, "gps": GPS(1, CardLocation.MONSTER_ZONE, seq % 5, 0x1),
        })
    cli5.state.handle_game_message(GameMessage.CHAINING, {
        "code": 20001443, "chain_player": 1, "chain_loc": CardLocation.MONSTER_ZONE, "chain_seq": 0, "desc": 0,
        "gps": GPS(1, CardLocation.MONSTER_ZONE, 0, 0x1),
    })
    cli5.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli5.state.handle_game_message(GameMessage.CHAIN_END, {})
    # Dimensional Barrier (83326048) + HINT_RACE Synchro/Monster type
    cli5.state.handle_game_message(GameMessage.CHAINING, {
        "code": 83326048, "chain_player": 0, "chain_loc": CardLocation.SPELL_ZONE, "chain_seq": 1, "desc": 0,
        "gps": GPS(0, CardLocation.SPELL_ZONE, 1, 0x1),
    })
    cli5.state.handle_game_message(GameMessage.HINT, {"hint_type": 8, "data": 14558127})
    cli5.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli5.state.handle_game_message(GameMessage.CHAIN_END, {})
    # Activation-turn lock: 女武神的骑行/转生炎兽/女武神 (37343995)
    cli5.state.handle_game_message(GameMessage.CHAINING, {
        "code": 37343995, "chain_player": 0, "chain_loc": CardLocation.MONSTER_ZONE, "chain_seq": 0, "desc": 0,
        "gps": GPS(0, CardLocation.MONSTER_ZONE, 0, 0x1),
    })
    cli5.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
    cli5.state.handle_game_message(GameMessage.CHAIN_END, {})

    le5 = cli5.get_state(since_event_id=0, compact=True)["duel"]["lingering_effects"]
    assert le5["turn_counters"]["opp_summons"] == 5
    assert le5["turn_counters"]["opp_monster_effects"] >= 1
    assert "相剑师-莫邪" in le5["used_this_turn"]["opponent"]
    r5_map = {r["name"]: r for r in le5["resolved_lingering"]}
    assert any("14558127" in t for t in r5_map["次元障壁"]["targets"])
    assert any("不能特殊召唤" in r["clause"] for r in le5["resolved_lingering"])

    # n) Deck Devastation / Crush Card / Eradicator / Full Force / Grinning Grave / Virus Dragon
    #    ("用对方回合计算的3回合内" -> counted_3_turns) & Evilswarm / Wicked Avatar (21208154)
    cli6 = YgoProClient(db)
    cli6.state.connected = True
    cli6.state.stage = "dueling"
    cli6.state.turn = 2
    cli6.state.turn_player = 1  # opponent's turn
    for cid, loc in (
        (4931121, CardLocation.SPELL_ZONE),   # 影之卡组破坏病毒
        (35027493, CardLocation.SPELL_ZONE),  # 魔之卡组破坏病毒
        (54974237, CardLocation.SPELL_ZONE),  # 暗之卡组破坏病毒
        (57728570, CardLocation.SPELL_ZONE),  # 死之卡组破坏病毒
        (85555787, CardLocation.SPELL_ZONE),  # 恶之卡组破坏病毒
        (22804644, CardLocation.MONSTER_ZONE),# 死亡病毒龙
        (21208154, CardLocation.MONSTER_ZONE),# 邪神 神之化身
    ):
        cli6.state.handle_game_message(GameMessage.CHAINING, {
            "code": cid, "chain_player": 0, "chain_loc": loc, "chain_seq": 0, "desc": 0,
            "gps": GPS(0, loc, 0, 0x1),
        })
        if cid == 54974237:
            cli6.state.handle_game_message(GameMessage.HINT, {"hint_type": 4, "data": 2})  # declared type hint
        cli6.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
        cli6.state.handle_game_message(GameMessage.CHAIN_END, {})
    r6 = {r["code"]: r for r in cli6.get_state(since_event_id=0, compact=True)["duel"]["lingering_effects"]["resolved_lingering"]}
    for vcode in (4931121, 35027493, 54974237, 57728570, 85555787, 22804644):
        assert vcode in r6
    assert r6[4931121]["expire_turn"] == 6 and r6[35027493]["expire_turn"] == 6
    assert r6[54974237]["expire_turn"] == 6 and r6[22804644]["expire_turn"] == 6
    assert r6[57728570]["expire_turn"] == 3  # 死毒：直到下个回合的结束时
    assert r6[21208154]["expire_turn"] == 4  # 邪神 神之化身：用对方回合计算的2回合内 (Turn 2 & Turn 4)

    # Final Countdown (95308449, Turn 2 -> Turn 21) & Lightforce Sword (49587034, Turn 2 -> Turn 8)
    for cid in (95308449, 49587034):
        cli6.state.handle_game_message(GameMessage.CHAINING, {
            "code": cid, "chain_player": 0, "chain_loc": CardLocation.SPELL_ZONE, "chain_seq": 1, "desc": 0,
            "gps": GPS(0, CardLocation.SPELL_ZONE, 1, 0x1),
        })
        cli6.state.handle_game_message(GameMessage.CHAIN_SOLVED, {"chain_index": 1})
        cli6.state.handle_game_message(GameMessage.CHAIN_END, {})
    r6b = {r["code"]: r for r in cli6.get_state(since_event_id=0, compact=True)["duel"]["lingering_effects"]["resolved_lingering"]}
    assert r6b[95308449]["expire_turn"] == 21 and r6b[95308449]["duration"] == "until_total_turn_20"
    assert r6b[49587034]["expire_turn"] == 8 and r6b[49587034]["duration"] == "counted_4_turns"

    # End-of-duel auto reconciliation audit (WIN -> reconcile_report.ok == True; stale record -> ok == False)
    cli6.state.handle_game_message(GameMessage.WIN, {"player": 0, "reason": 0})
    win_snap = cli6.get_state(since_event_id=0, compact=True)
    assert win_snap["reconcile_report"]["ok"] is True
    assert win_snap["reconcile_report"]["checked_cards"] >= 2
    # Simulate an unpruned stale record and ensure reconcile catches it
    cli6.state.lingering_records.append({"turn": 1, "expire_turn": 1, "code": 999999, "name": "StaleTest"})
    bad_rep = cli6.state.run_reconcile_audit()
    assert bad_rep["ok"] is False and any(a["kind"] == "stale_lingering_record" for a in bad_rep["anomalies"])

    # o) Sweep bundled DB across all lingering/OPD/restriction/skip/delayed categories (0 misses)
    import re as _re
    for _pat in (
        r"这次决斗中|发动的决斗中",
        r"(?:在|各自的)决斗中.*?(?:只能|各能|1次)",
        r"下[一]?次的自己回合",
        r"直到下个?回合",
        r"(?:这个回合的)?结束阶段.*?(?:破坏|特殊召唤|加入手卡|除外)",
        r"(?:这个回合|发动的回合)，自己(?:不是|不能|以外)",
        r"跳过",
    ):
        _rx = _re.compile(_pat)
        for _card in db.cards.values():
            if _card.desc and _rx.search(_card.desc):
                cli3.state.lingering_records.clear()
                if "把这张卡从手卡" in _card.desc or "把手卡的这张卡" in _card.desc or "手卡发动" in _card.desc:
                    _loc = CardLocation.HAND
                elif "把墓地的这张卡" in _card.desc or "这张卡在墓地存在" in _card.desc or "从自己墓地把这张卡" in _card.desc or "墓地的这张卡" in _card.desc:
                    _loc = CardLocation.GRAVE
                elif "从场上离开的场合" in _card.desc:
                    _loc = CardLocation.GRAVE
                elif _card.type & 0x6:
                    _loc = CardLocation.SPELL_ZONE
                else:
                    _loc = CardLocation.MONSTER_ZONE
                cli3.state._record_lingering_from_chain(
                    ChainItem(chain_index=1, controller=0, location=_loc, sequence=0, code=_card.id, name=_card.name, desc="")
                )
                assert cli3.state.lingering_records, f"Lingering miss on {_card.id} {_card.name}"

    print("[PASS] All prompt decoders, validators, column warnings, banlist, compact, cursor & lingering effect checks passed!")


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

from __future__ import annotations

import socket
import struct
from dataclasses import dataclass, field
from typing import Any, Optional

from .enums import CLIENT_VERSION, CtosMessage, GameMessage, Query, StocMessage


def encode_utf16le_fixed(text: str, char_len: int) -> bytes:
    """Match BinaryExtensions.WriteUnicode(text, len): char_len * 2 bytes, 0xCC padded, 0x0000 terminated."""
    buf = bytearray([0xCC] * (char_len * 2))
    truncated = text[: max(0, char_len - 1)]
    encoded = truncated.encode("utf-16-le")
    buf[: len(encoded)] = encoded
    if len(encoded) + 2 <= len(buf):
        buf[len(encoded) : len(encoded) + 2] = b"\x00\x00"
    else:
        buf[-2:] = b"\x00\x00"
    return bytes(buf)


def encode_utf16le_var(text: str) -> bytes:
    return text.encode("utf-16-le") + b"\x00\x00"


def decode_utf16le(raw: bytes) -> str:
    text = raw.decode("utf-16-le", errors="replace")
    nul = text.find("\x00")
    if nul != -1:
        text = text[:nul]
    return text


def pack_packet(func_id: int, payload: bytes = b"") -> bytes:
    total_len = 1 + len(payload)
    return struct.pack("<HB", total_len, func_id & 0xFF) + payload


def recv_exact(sock: socket.socket, n: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < n:
        chunk = sock.recv(n - len(chunks))
        if not chunk:
            raise EOFError("Socket closed by remote peer")
        chunks.extend(chunk)
    return bytes(chunks)


def read_packet_from_socket(sock: socket.socket) -> tuple[int, bytes]:
    hdr = recv_exact(sock, 2)
    (length,) = struct.unpack("<H", hdr)
    if length == 0:
        return 0, b""
    body = recv_exact(sock, length)
    return body[0], body[1:]


@dataclass
class GPS:
    controller: int = 0
    location: int = 0
    sequence: int = 0
    position: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "controller": self.controller,
            "location": self.location,
            "sequence": self.sequence,
            "position": self.position,
        }


class BinaryReader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    @property
    def length(self) -> int:
        return len(self.data)

    @property
    def remaining(self) -> int:
        return len(self.data) - self.pos

    def seek(self, pos: int) -> None:
        self.pos = max(0, min(len(self.data), pos))

    def read_bytes(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise EOFError(f"Attempted to read {n} bytes at {self.pos}/{len(self.data)}")
        out = self.data[self.pos : self.pos + n]
        self.pos += n
        return out

    def read_u8(self) -> int:
        return self.read_bytes(1)[0]

    def read_i8(self) -> int:
        return struct.unpack("<b", self.read_bytes(1))[0]

    def read_u16(self) -> int:
        return struct.unpack("<H", self.read_bytes(2))[0]

    def read_i16(self) -> int:
        return struct.unpack("<h", self.read_bytes(2))[0]

    def read_u32(self) -> int:
        return struct.unpack("<I", self.read_bytes(4))[0]

    def read_i32(self) -> int:
        return struct.unpack("<i", self.read_bytes(4))[0]

    def read_unicode(self, char_len: int) -> str:
        raw = self.read_bytes(min(char_len * 2, self.remaining))
        return decode_utf16le(raw)

    def read_all_unicode(self) -> str:
        raw = self.data[self.pos :]
        self.pos = len(self.data)
        return decode_utf16le(raw)

    def read_to_end(self) -> bytes:
        raw = self.data[self.pos :]
        self.pos = len(self.data)
        return raw

    def read_gps(self) -> GPS:
        c, l, s, p = self.read_bytes(4)
        return GPS(controller=c, location=l, sequence=s, position=p)

    def read_short_gps(self) -> GPS:
        c, l, s = self.read_bytes(3)
        return GPS(controller=c, location=l, sequence=s, position=1)


# ---------- CTOS Packet Builders ----------


def build_ctos_external_address(hostname: str, real_ip: int = 0) -> bytes:
    payload = struct.pack("<I", real_ip) + encode_utf16le_var(hostname)
    return pack_packet(CtosMessage.EXTERNAL_ADDRESS, payload)


def build_ctos_player_info(name: str) -> bytes:
    return pack_packet(CtosMessage.PLAYER_INFO, encode_utf16le_fixed(name, 20))


def build_ctos_join_game(password: str = "", version: int = CLIENT_VERSION, gameid: int = 0) -> bytes:
    payload = (
        struct.pack("<hBBi", version, 0xCC, 0xCC, gameid)
        + encode_utf16le_fixed(password, 20)
    )
    return pack_packet(CtosMessage.JOIN_GAME, payload)


def build_ctos_update_deck(main: list[int], extra: list[int], side: list[int]) -> bytes:
    header = struct.pack("<ii", len(main) + len(extra), len(side))
    body = b"".join(struct.pack("<i", cid) for cid in (*main, *extra, *side))
    return pack_packet(CtosMessage.UPDATE_DECK, header + body)


def build_ctos_hand_result(res: int) -> bytes:
    # 1=scissors, 2=rock, 3=paper
    return pack_packet(CtosMessage.HAND_RESULT, struct.pack("<B", res))


def build_ctos_tp_result(go_first: bool) -> bytes:
    return pack_packet(CtosMessage.TP_RESULT, struct.pack("<B", 1 if go_first else 0))


def build_ctos_response(resp_bytes: bytes) -> bytes:
    return pack_packet(CtosMessage.RESPONSE, resp_bytes)


def build_ctos_chat(text: str) -> bytes:
    return pack_packet(CtosMessage.CHAT, encode_utf16le_var(text))


def build_ctos_simple(msg: CtosMessage) -> bytes:
    return pack_packet(msg, b"")


def build_ctos_kick(pos: int) -> bytes:
    return pack_packet(CtosMessage.HS_KICK, struct.pack("<B", pos))


# ---------- Query Card Data Parser ----------


def parse_card_query(r: BinaryReader) -> dict[str, Any]:
    flags = r.read_i32()
    res: dict[str, Any] = {"flags": flags}
    if flags & Query.CODE:
        res["code"] = r.read_i32()
    if flags & Query.POSITION:
        res["gps"] = r.read_gps()
    if flags & Query.ALIAS:
        res["alias"] = r.read_i32()
    if flags & Query.TYPE:
        res["type"] = r.read_i32()
    if flags & Query.LEVEL:
        res["level"] = r.read_i32()
    if flags & Query.RANK:
        res["rank"] = r.read_i32()
    if flags & Query.ATTRIBUTE:
        res["attribute"] = r.read_i32()
    if flags & Query.RACE:
        res["race"] = r.read_i32()
    if flags & Query.ATTACK:
        res["attack"] = r.read_i32()
    if flags & Query.DEFENCE:
        res["defense"] = r.read_i32()
    if flags & Query.BASE_ATTACK:
        res["base_attack"] = r.read_i32()
    if flags & Query.BASE_DEFENCE:
        res["base_defense"] = r.read_i32()
    if flags & Query.REASON:
        res["reason"] = r.read_i32()
    if flags & Query.REASON_CARD:
        res["reason_card"] = r.read_i32()
    if flags & Query.EQUIP_CARD:
        res["equip_target"] = r.read_gps()
    if flags & Query.TARGET_CARD:
        cnt = r.read_i32()
        res["targets"] = [r.read_gps() for _ in range(cnt)]
    if flags & Query.OVERLAY_CARD:
        cnt = r.read_i32()
        res["overlay_codes"] = [r.read_i32() for _ in range(cnt)]
    if flags & Query.COUNTERS:
        cnt = r.read_i32()
        counters: dict[int, int] = {}
        for _ in range(cnt):
            val = r.read_u32()
            ctype = val & 0xFFFF
            ccount = (val >> 16) & 0xFFFF
            counters[ctype] = ccount
        res["counters"] = counters
    if flags & Query.OWNER:
        res["owner"] = r.read_i32()
    if flags & Query.STATUS:
        status = r.read_i32()
        res["status"] = status
        res["disabled"] = (status & 1) == 1
        res["semi_nomi_summoned"] = (status & 8) == 8
    if flags & Query.LSCALE:
        res["lscale"] = r.read_i32()
    if flags & Query.RSCALE:
        res["rscale"] = r.read_i32()
    if flags & Query.LINK:
        res["link_rating"] = r.read_i32()
        res["link_marker"] = r.read_i32()
    return res


# ---------- STOC & GameMessage Parsers ----------


def parse_stoc_packet(msg_id: int, payload: bytes) -> dict[str, Any]:
    r = BinaryReader(payload)
    try:
        stoc = StocMessage(msg_id)
    except ValueError:
        return {"stoc": msg_id, "name": f"UnknownStoc({msg_id})", "raw_hex": payload.hex()}

    if stoc == StocMessage.GAME_MSG:
        if r.remaining < 1:
            return {"stoc": stoc, "name": "GAME_MSG", "game_msg": 0, "data": b""}
        gm_id = r.read_u8()
        return {"stoc": stoc, "name": "GAME_MSG", "game_msg": gm_id, "data": r.read_to_end()}

    if stoc == StocMessage.ERROR_MSG:
        err_type = r.read_u8() if r.remaining >= 1 else 0
        code = 0
        if r.remaining >= 7:
            r.read_bytes(3)
            code = r.read_i32()
        return {
            "stoc": stoc,
            "name": "ERROR_MSG",
            "error_type": err_type,
            "code": code,
            "subcode": (code >> 28) & 0xF,
            "card_id": code & 0xFFFFFFF,
        }

    if stoc in (StocMessage.SELECT_HAND, StocMessage.SELECT_TP, StocMessage.CHANGE_SIDE,
                StocMessage.WAITING_SIDE, StocMessage.CREATE_GAME, StocMessage.LEAVE_GAME,
                StocMessage.DUEL_START, StocMessage.DUEL_END, StocMessage.TP_RESULT,
                StocMessage.TEAMMATE_SURRENDER):
        return {"stoc": stoc, "name": stoc.name}

    if stoc == StocMessage.HAND_RESULT:
        res1 = r.read_u8() if r.remaining >= 1 else 0
        res2 = r.read_u8() if r.remaining >= 1 else 0
        return {"stoc": stoc, "name": "HAND_RESULT", "self_res": res1, "opp_res": res2}

    if stoc == StocMessage.DECK_COUNT:
        vals = [r.read_i16() for _ in range(6)] if r.remaining >= 12 else [0] * 6
        return {
            "stoc": stoc,
            "name": "DECK_COUNT",
            "p0_main": vals[0], "p0_extra": vals[1], "p0_side": vals[2],
            "p1_main": vals[3], "p1_extra": vals[4], "p1_side": vals[5],
        }

    if stoc == StocMessage.JOIN_GAME:
        lflist = r.read_u32()
        rule = r.read_u8()
        mode = r.read_u8()
        master_rule = r.read_u8()
        no_check_deck = r.read_u8() != 0
        no_shuffle_deck = r.read_u8() != 0
        r.read_bytes(3)
        start_lp = r.read_i32()
        start_hand = r.read_u8()
        draw_count = r.read_u8()
        time_limit = r.read_i16()
        return {
            "stoc": stoc,
            "name": "JOIN_GAME",
            "lflist": lflist,
            "rule": rule,
            "mode": mode,
            "master_rule": master_rule,
            "no_check_deck": no_check_deck,
            "no_shuffle_deck": no_shuffle_deck,
            "start_lp": start_lp,
            "start_hand": start_hand,
            "draw_count": draw_count,
            "time_limit": time_limit,
        }

    if stoc == StocMessage.TYPE_CHANGE:
        t = r.read_u8()
        return {
            "stoc": stoc,
            "name": "TYPE_CHANGE",
            "slot": t & 0xF,
            "is_host": ((t >> 4) & 0xF) != 0,
        }

    if stoc == StocMessage.REPLAY:
        return {"stoc": stoc, "name": "REPLAY", "size": len(payload), "data": bytes(payload)}

    if stoc == StocMessage.TIME_LIMIT:
        player = r.read_u8()
        r.read_u8()
        left_time = r.read_i16()
        return {"stoc": stoc, "name": "TIME_LIMIT", "player": player, "left_time": left_time}

    if stoc == StocMessage.CHAT:
        player_type = r.read_i16() if r.remaining >= 2 else 0
        text = r.read_all_unicode()
        return {"stoc": stoc, "name": "CHAT", "player_type": player_type, "text": text}

    if stoc == StocMessage.HS_PLAYER_ENTER:
        name = r.read_unicode(20)
        pos = r.read_u8() & 3
        return {"stoc": stoc, "name": "HS_PLAYER_ENTER", "player_name": name, "pos": pos}

    if stoc == StocMessage.HS_PLAYER_CHANGE:
        status = r.read_u8()
        return {
            "stoc": stoc,
            "name": "HS_PLAYER_CHANGE",
            "pos": (status >> 4) & 0xF,
            "state": status & 0xF,
        }

    if stoc == StocMessage.HS_WATCH_CHANGE:
        cnt = r.read_u16()
        return {"stoc": stoc, "name": "HS_WATCH_CHANGE", "watch_count": cnt}

    return {"stoc": stoc, "name": stoc.name, "raw_hex": payload.hex()}


def parse_game_message(gm_id: int, data: bytes) -> dict[str, Any]:
    r = BinaryReader(data)
    try:
        gm = GameMessage(gm_id)
    except ValueError:
        return {"gm": gm_id, "name": f"UnknownGM({gm_id})", "raw_hex": data.hex()}

    out: dict[str, Any] = {"gm": gm, "name": gm.name}

    if gm in (GameMessage.RETRY, GameMessage.WAITING, GameMessage.REVERSE_DECK,
              GameMessage.CHAIN_END, GameMessage.ATTACK_DISABLED, GameMessage.SET,
              GameMessage.SUMMONED, GameMessage.SPSUMMONED, GameMessage.FLIPSUMMONED,
              GameMessage.DAMAGE_STEP_START, GameMessage.DAMAGE_STEP_END,
              GameMessage.SIBYL_QUIT):
        return out

    if gm == GameMessage.HINT:
        hint_type = r.read_u8()
        player = r.read_u8()
        hint_data = r.read_i32()
        out.update({"hint_type": hint_type, "player": player, "data": hint_data})
        return out

    if gm == GameMessage.START:
        player_type = r.read_u8()
        master_rule = 0
        if len(data) > 17:
            master_rule = r.read_u8()
        lp0 = r.read_i32()
        lp1 = r.read_i32()
        p0_deck = r.read_i16()
        p0_extra = r.read_i16()
        p1_deck = r.read_i16()
        p1_extra = r.read_i16()
        out.update({
            "player_type": player_type,
            "is_first": (player_type & 0xF) <= 0,
            "is_observer": (player_type & 0xF0) > 0,
            "master_rule": master_rule,
            "lp0": lp0,
            "lp1": lp1,
            "p0_deck": p0_deck,
            "p0_extra": p0_extra,
            "p1_deck": p1_deck,
            "p1_extra": p1_extra,
        })
        return out

    if gm == GameMessage.WIN:
        out["player"] = r.read_u8()
        out["reason"] = r.read_u8()
        return out

    if gm == GameMessage.UPDATE_DATA:
        player = r.read_u8()
        location = r.read_u8()
        entries: list[Optional[dict[str, Any]]] = []
        while r.remaining >= 4:
            block_len = r.read_i32()
            if block_len == 4:
                entries.append(None)
                continue
            if block_len < 4:
                break
            start_pos = r.pos
            try:
                q = parse_card_query(r)
                entries.append(q)
            except EOFError:
                break
            r.seek(start_pos + block_len - 4)
        out.update({"player": player, "location": location, "entries": entries})
        return out

    if gm == GameMessage.UPDATE_CARD:
        gps = r.read_short_gps()
        block_len = r.read_i32()
        query = parse_card_query(r) if (block_len > 4 and r.remaining >= 4) else {}
        out.update({"gps": gps, "block_len": block_len, "query": query})
        return out

    if gm == GameMessage.SELECT_BATTLECMD:
        player = r.read_u8()
        act_cnt = r.read_u8()
        activatables = []
        for idx in range(act_cnt):
            code = r.read_i32()
            gps = r.read_short_gps()
            desc = r.read_i32()
            activatables.append({"index": idx, "code": code, "gps": gps, "desc": desc})
        atk_cnt = r.read_u8()
        attackers = []
        for idx in range(atk_cnt):
            code = r.read_i32()
            gps = r.read_short_gps()
            dir_flag = r.read_u8()
            attackers.append({"index": idx, "code": code, "gps": gps, "can_direct": dir_flag != 0})
        can_mp2 = r.read_u8() != 0
        can_ep = r.read_u8() != 0
        out.update({
            "player": player,
            "activatables": activatables,
            "attackers": attackers,
            "can_mp2": can_mp2,
            "can_ep": can_ep,
        })
        return out

    if gm == GameMessage.SELECT_IDLECMD:
        player = r.read_u8()
        categories = ["summons", "spsummons", "pos_changes", "msets", "ssets"]
        for cat in categories:
            cnt = r.read_u8()
            items = []
            for idx in range(cnt):
                code = r.read_i32()
                gps = r.read_short_gps()
                items.append({"index": idx, "code": code, "gps": gps})
            out[cat] = items
        act_cnt = r.read_u8()
        activatables = []
        for idx in range(act_cnt):
            code = r.read_i32()
            gps = r.read_short_gps()
            desc = r.read_i32()
            activatables.append({"index": idx, "code": code, "gps": gps, "desc": desc})
        can_bp = r.read_u8() != 0
        can_ep = r.read_u8() != 0
        can_shuffle = r.read_u8() != 0 if r.remaining >= 1 else False
        out.update({
            "player": player,
            "activatables": activatables,
            "can_bp": can_bp,
            "can_ep": can_ep,
            "can_shuffle": can_shuffle,
        })
        return out

    if gm == GameMessage.SELECT_EFFECTYN:
        player = r.read_u8()
        code = r.read_i32()
        gps = r.read_short_gps()
        _pad = r.read_u8()
        desc = r.read_i32()
        out.update({"player": player, "code": code, "gps": gps, "desc": desc})
        return out

    if gm == GameMessage.SELECT_YESNO:
        out["player"] = r.read_u8()
        out["desc"] = r.read_i32()
        return out

    if gm == GameMessage.SELECT_OPTION:
        player = r.read_u8()
        cnt = r.read_u8()
        descs = [r.read_i32() for _ in range(cnt)]
        out.update({"player": player, "descs": descs})
        return out

    if gm == GameMessage.SELECT_CARD:
        player = r.read_u8()
        cancelable = r.read_u8() != 0
        min_sel = r.read_u8()
        max_sel = r.read_u8()
        cnt = r.read_u8()
        cards = []
        for idx in range(cnt):
            code = r.read_i32()
            gps = r.read_gps()
            cards.append({"index": idx, "code": code, "gps": gps})
        out.update({
            "player": player,
            "cancelable": cancelable,
            "min": min_sel,
            "max": max_sel,
            "cards": cards,
        })
        return out

    if gm == GameMessage.SELECT_UNSELECT:
        player = r.read_u8()
        finishable = r.read_u8() != 0
        cancelable = r.read_u8() != 0
        min_sel = r.read_u8()
        max_sel = r.read_u8()
        sel_cnt = r.read_u8()
        selectable = []
        for idx in range(sel_cnt):
            code = r.read_i32()
            gps = r.read_gps()
            selectable.append({"index": idx, "code": code, "gps": gps})
        unsel_cnt = r.read_u8()
        unselectable = []
        for i in range(unsel_cnt):
            code = r.read_i32()
            gps = r.read_gps()
            unselectable.append({"index": sel_cnt + i, "code": code, "gps": gps})
        out.update({
            "player": player,
            "finishable": finishable,
            "cancelable": cancelable,
            "min": min_sel,
            "max": max_sel,
            "selectable": selectable,
            "unselectable": unselectable,
        })
        return out

    if gm == GameMessage.SELECT_CHAIN:
        player = r.read_u8()
        cnt = r.read_u8()
        spe_count = r.read_u8()
        # Standard YGOPro2 has 2x int32 hints (11 + 14*cnt == len(data))
        if len(data) == 11 + 14 * cnt:
            hint0 = r.read_i32()
            hint1 = r.read_i32()
        elif len(data) == 3 + 14 * cnt:
            hint0 = 0
            hint1 = 0
        elif len(data) == 11 + 13 * cnt:
            hint0 = r.read_i32()
            hint1 = r.read_i32()
        else:
            # Default to standard YGOPro2 layout
            hint0 = r.read_i32() if r.remaining >= 4 else 0
            hint1 = r.read_i32() if r.remaining >= 4 else 0
        has_flag = len(data) != (11 + 13 * cnt)
        chains = []
        for idx in range(cnt):
            flag = r.read_u8() if has_flag else 0
            forced = r.read_u8() != 0
            code = r.read_i32() % 1000000000
            gps = r.read_gps()
            desc = r.read_i32()
            chains.append({
                "index": idx,
                "flag": flag,
                "forced": forced,
                "code": code,
                "gps": gps,
                "desc": desc,
            })
        out.update({
            "player": player,
            "spe_count": spe_count,
            "hint0": hint0,
            "hint1": hint1,
            "chains": chains,
        })
        return out

    if gm in (GameMessage.SELECT_PLACE, GameMessage.SELECT_DISFIELD):
        player = r.read_u8()
        cnt = r.read_u8()
        cancelable = False
        if cnt == 0:
            cancelable = True
            cnt = 1
        raw_mask = r.read_u32()
        field_mask = (~raw_mask) & 0xFFFFFFFF
        out.update({
            "player": player,
            "count": cnt,
            "cancelable": cancelable,
            "field_mask": field_mask,
        })
        return out

    if gm == GameMessage.SELECT_POSITION:
        player = r.read_u8()
        code = r.read_i32()
        positions = r.read_u8()
        out.update({"player": player, "code": code, "positions": positions})
        return out

    if gm == GameMessage.SELECT_TRIBUTE:
        player = r.read_u8()
        cancelable = r.read_u8() != 0
        min_sel = r.read_u8()
        max_sel = r.read_u8()
        cnt = r.read_u8()
        cards = []
        for idx in range(cnt):
            code = r.read_i32()
            gps = r.read_short_gps()
            tribute_val = r.read_u8()
            cards.append({"index": idx, "code": code, "gps": gps, "tribute_value": tribute_val})
        out.update({
            "player": player,
            "cancelable": cancelable,
            "min": min_sel,
            "max": max_sel,
            "cards": cards,
        })
        return out

    if gm in (GameMessage.SORT_CARD, GameMessage.SORT_CHAIN):
        player = r.read_u8()
        cnt = r.read_u8()
        cards = []
        for idx in range(cnt):
            code = r.read_i32()
            gps = r.read_short_gps()
            cards.append({"index": idx, "code": code, "gps": gps})
        out.update({"player": player, "cards": cards})
        return out

    if gm == GameMessage.SELECT_COUNTER:
        # Check exact length for 1-byte vs 2-byte count format
        short_mode = (len(data) - 5) % 8 == 0 and (len(data) < 6 or (len(data) - 6) % 9 != 0 or data[4] * 8 + 5 == len(data))
        if len(data) >= 6 and data[5] * 9 + 6 == len(data):
            short_mode = False
        elif len(data) >= 5 and data[4] * 8 + 5 == len(data):
            short_mode = True
        player = r.read_u8()
        counter_type = r.read_u16()
        required = r.read_u8() if short_mode else r.read_u16()
        cnt = r.read_u8()
        cards = []
        for idx in range(cnt):
            code = r.read_i32()
            gps = r.read_short_gps()
            avail = r.read_u8() if short_mode else r.read_u16()
            cards.append({"index": idx, "code": code, "gps": gps, "available": avail})
        out.update({
            "player": player,
            "counter_type": counter_type,
            "required": required,
            "cards": cards,
        })
        return out

    if gm == GameMessage.SELECT_SUM:
        overflow = r.read_u8() != 0
        player = r.read_u8()
        target_sum = r.read_i32()
        min_sel = max(1, r.read_u8())
        max_sel_raw = r.read_u8()
        max_sel = 99 if max_sel_raw < 1 else max_sel_raw

        def _read_sum_card(idx: int) -> dict[str, Any]:
            code = r.read_i32()
            gps = r.read_short_gps()
            op_param = r.read_u32()
            if op_param & 0x80000000:
                v1 = op_param & 0x7FFFFFFF
                v2 = v1
            else:
                v1 = op_param & 0xFFFF
                v2 = (op_param >> 16) & 0xFFFF
                if v2 == 0:
                    v2 = v1
            return {"index": idx, "code": code, "gps": gps, "val1": v1, "val2": v2}

        must_cnt = r.read_u8()
        must_cards = [_read_sum_card(i) for i in range(must_cnt)]
        can_cnt = r.read_u8()
        can_cards = [_read_sum_card(i) for i in range(can_cnt)]
        out.update({
            "overflow": overflow,
            "player": player,
            "target_sum": target_sum,
            "min": min_sel,
            "max": max_sel,
            "must_cards": must_cards,
            "can_cards": can_cards,
        })
        return out

    if gm == GameMessage.CONFIRM_DECKTOP:
        player = r.read_u8()
        cnt = r.read_u8()
        cards = [{"code": r.read_i32(), "gps": r.read_short_gps()} for _ in range(cnt)]
        out.update({"player": player, "cards": cards})
        return out

    if gm == GameMessage.CONFIRM_CARDS:
        player = r.read_u8()
        if len(data) >= 3 and (len(data) - 3) == data[2] * 7:
            skip_panel = r.read_u8() != 0
            cnt = r.read_u8()
        else:
            skip_panel = False
            cnt = r.read_u8()
        cards = [{"code": r.read_i32(), "gps": r.read_short_gps()} for _ in range(cnt)]
        out.update({"player": player, "skip_panel": skip_panel, "cards": cards})
        return out

    if gm in (GameMessage.SHUFFLE_DECK, GameMessage.SHUFFLE_HAND,
              GameMessage.REFRESH_DECK, GameMessage.SWAP_GRAVE_DECK,
              GameMessage.SHUFFLE_EXTRA, GameMessage.ROCK_PAPER_SCISSORS):
        out["player"] = r.read_u8()
        return out

    if gm == GameMessage.SHUFFLE_SET_CARD:
        # Handle both [loc, count, old..., new...] and [count, old..., new...]
        if len(data) >= 2 and (len(data) - 2) == data[1] * 8:
            location = r.read_u8()
            cnt = r.read_u8()
        else:
            location = 0
            cnt = r.read_u8()
        old_gps = [r.read_gps() for _ in range(cnt)]
        new_gps = [r.read_gps() for _ in range(cnt)]
        out.update({"location": location, "old_gps": old_gps, "new_gps": new_gps})
        return out

    if gm == GameMessage.DECK_TOP:
        out["player"] = r.read_u8()
        out["offset"] = r.read_u8()
        out["code"] = r.read_i32()
        return out

    if gm == GameMessage.CONFIRM_EXTRATOP:
        player = r.read_u8()
        cnt = r.read_u8()
        cards = [{"code": r.read_i32(), "gps": r.read_short_gps()} for _ in range(cnt)]
        out.update({"player": player, "cards": cards})
        return out

    if gm == GameMessage.NEW_TURN:
        out["player"] = r.read_u8()
        return out

    if gm == GameMessage.NEW_PHASE:
        out["phase"] = r.read_u16()
        return out

    if gm == GameMessage.MOVE:
        code = r.read_i32()
        from_gps = r.read_gps()
        to_gps = r.read_gps()
        reason = r.read_i32() if r.remaining >= 4 else 0
        out.update({"code": code, "from_gps": from_gps, "to_gps": to_gps, "reason": reason})
        return out

    if gm == GameMessage.POS_CHANGE:
        code = r.read_i32()
        gps = r.read_gps()
        new_pos = r.read_u8()
        out.update({"code": code, "gps": gps, "new_pos": new_pos})
        return out

    if gm == GameMessage.SWAP:
        code1 = r.read_i32()
        gps1 = r.read_gps()
        code2 = r.read_i32()
        gps2 = r.read_gps()
        out.update({"code1": code1, "gps1": gps1, "code2": code2, "gps2": gps2})
        return out

    if gm == GameMessage.FIELD_DISABLED:
        out["zone_mask"] = r.read_u32()
        return out

    if gm in (GameMessage.SUMMONING, GameMessage.SPSUMMONING, GameMessage.FLIPSUMMONING):
        code = r.read_i32()
        gps = r.read_gps() if r.remaining >= 4 else r.read_short_gps()
        out.update({"code": code, "gps": gps})
        return out

    if gm == GameMessage.CHAINING:
        code = r.read_i32()
        gps = r.read_gps()
        player = r.read_u8() if r.remaining >= 1 else gps.controller
        loc = r.read_u8() if r.remaining >= 1 else gps.location
        seq = r.read_u8() if r.remaining >= 1 else gps.sequence
        desc = r.read_i32() if r.remaining >= 4 else 0
        out.update({"code": code, "gps": gps, "chain_player": player, "chain_loc": loc, "chain_seq": seq, "desc": desc})
        return out

    if gm == GameMessage.CHAINED:
        out["chain_count"] = r.read_u8()
        return out

    if gm in (GameMessage.CHAIN_SOLVING, GameMessage.CHAIN_SOLVED,
              GameMessage.CHAIN_NEGATED, GameMessage.CHAIN_DISABLED):
        out["chain_index"] = r.read_u8()
        return out

    if gm in (GameMessage.CARD_SELECTED, GameMessage.BECOME_TARGET):
        cnt = r.read_u8()
        out["targets"] = [r.read_gps() for _ in range(cnt)]
        return out

    if gm == GameMessage.RANDOM_SELECTED:
        player = r.read_u8()
        cnt = r.read_u8()
        out.update({"player": player, "targets": [r.read_gps() for _ in range(cnt)]})
        return out

    if gm == GameMessage.DRAW:
        player = r.read_u8()
        cnt = r.read_u8()
        codes = [r.read_i32() & 0x7FFFFFFF for _ in range(cnt)]
        out.update({"player": player, "codes": codes})
        return out

    if gm in (GameMessage.DAMAGE, GameMessage.RECOVER, GameMessage.LPUPDATE, GameMessage.PAY_LPCOST):
        out["player"] = r.read_u8()
        out["amount"] = r.read_i32()
        return out

    if gm in (GameMessage.EQUIP, GameMessage.CARD_TARGET):
        out["source"] = r.read_gps()
        out["target"] = r.read_gps()
        return out

    if gm in (GameMessage.UNEQUIP, GameMessage.CANCEL_TARGET):
        out["source"] = r.read_gps()
        return out

    if gm in (GameMessage.ADD_COUNTER, GameMessage.REMOVE_COUNTER):
        out["counter_type"] = r.read_u16()
        out["gps"] = r.read_short_gps()
        out["count"] = r.read_u16()
        return out

    if gm == GameMessage.ATTACK:
        out["attacker"] = r.read_gps()
        out["defender"] = r.read_gps()
        return out

    if gm == GameMessage.BATTLE:
        att_gps = r.read_short_gps()
        r.read_u8()
        att_atk = r.read_i32()
        att_def = r.read_i32()
        r.read_u8()
        def_gps = r.read_short_gps()
        r.read_u8()
        def_atk = r.read_i32()
        def_def = r.read_i32()
        r.read_u8()
        out.update({
            "attacker_gps": att_gps, "attacker_atk": att_atk, "attacker_def": att_def,
            "defender_gps": def_gps, "defender_atk": def_atk, "defender_def": def_def,
        })
        return out

    if gm == GameMessage.MISSED_EFFECT:
        gps = r.read_gps() if r.remaining >= 8 else GPS()
        code = r.read_i32() if r.remaining >= 4 else 0
        out.update({"gps": gps, "code": code})
        return out

    if gm in (GameMessage.TOSS_COIN, GameMessage.TOSS_DICE):
        player = r.read_u8()
        cnt = r.read_u8()
        results = [r.read_u8() for _ in range(cnt)]
        out.update({"player": player, "results": results})
        return out

    if gm == GameMessage.HAND_RESULT:
        packed = r.read_u8()
        out["p0_res"] = packed & 3
        out["p1_res"] = (packed >> 2) & 3
        return out

    if gm in (GameMessage.ANNOUNCE_RACE, GameMessage.ANNOUNCE_ATTRIB):
        out["player"] = r.read_u8()
        out["count"] = r.read_u8()
        out["available_mask"] = r.read_u32()
        return out

    if gm == GameMessage.ANNOUNCE_CARD:
        out["player"] = r.read_u8()
        cnt = r.read_u8()
        out["opcodes"] = [r.read_i32() for _ in range(cnt)]
        return out

    if gm == GameMessage.ANNOUNCE_NUMBER:
        out["player"] = r.read_u8()
        cnt = r.read_u8()
        out["numbers"] = [r.read_u32() for _ in range(cnt)]
        return out

    if gm == GameMessage.CARD_HINT:
        out["gps"] = r.read_gps()
        out["hint_type"] = r.read_u8()
        out["data"] = r.read_i32()
        return out

    if gm == GameMessage.PLAYER_HINT:
        out["player"] = r.read_u8()
        out["hint_type"] = r.read_u8()
        out["data"] = r.read_i32()
        return out

    if gm == GameMessage.TAG_SWAP:
        player = r.read_u8()
        deck_cnt = r.read_u8()
        extra_cnt = r.read_u8()
        faceup_extra = r.read_u8()
        hand_cnt = r.read_u8()
        top_deck = r.read_i32() if deck_cnt > 0 else 0
        hand_codes = [r.read_i32() & 0x7FFFFFFF for _ in range(hand_cnt)]
        extra_codes = [r.read_i32() & 0x7FFFFFFF for _ in range(extra_cnt)]
        out.update({
            "player": player,
            "deck_count": deck_cnt,
            "extra_count": extra_cnt,
            "faceup_extra": faceup_extra,
            "top_deck": top_deck,
            "hand_codes": hand_codes,
            "extra_codes": extra_codes,
        })
        return out

    if gm == GameMessage.RELOAD_FIELD:
        mr = (r.read_u8() + 1) % 256
        players_data = []
        for p in range(2):
            lp = r.read_i32()
            mz = []
            for seq in range(7):
                flag = r.read_u8()
                if flag > 0:
                    pos = r.read_u8()
                    xyz = r.read_u8()
                    mz.append({"seq": seq, "pos": pos, "xyz_count": xyz})
            sz = []
            for seq in range(8):
                flag = r.read_u8()
                if flag > 0:
                    pos = r.read_u8()
                    sz.append({"seq": seq, "pos": pos})
            deck_cnt = r.read_u8()
            hand_cnt = r.read_u8()
            grave_cnt = r.read_u8()
            removed_cnt = r.read_u8()
            extra_cnt = r.read_u8()
            extra_faceup = r.read_u8()
            players_data.append({
                "lp": lp, "mz": mz, "sz": sz,
                "deck_count": deck_cnt, "hand_count": hand_cnt,
                "grave_count": grave_cnt, "removed_count": removed_cnt,
                "extra_count": extra_cnt, "extra_faceup": extra_faceup,
            })
        out.update({"master_rule": mr, "players": players_data})
        return out

    if gm == GameMessage.AI_NAME:
        strlen = r.read_u16()
        raw = r.read_bytes(min(strlen + 1, r.remaining))
        out["ai_name"] = raw.rstrip(b"\x00").decode("utf-8", errors="replace")
        return out

    if gm == GameMessage.SHOW_HINT:
        if r.remaining >= 2:
            r.read_u16()
        out["text"] = r.read_to_end().rstrip(b"\x00").decode("utf-8", errors="replace")
        return out

    if gm == GameMessage.MATCH_KILL:
        out["code"] = r.read_i32()
        return out

    if gm == GameMessage.DUEL_WINNER:
        if r.remaining >= 2:
            out["player"] = r.read_u8()
            out["reason"] = r.read_u8()
        return out

    if gm == GameMessage.SIBYL_CHAT:
        out["text"] = r.read_all_unicode()
        return out

    if gm == GameMessage.SIBYL_REPLAY:
        out["size"] = len(data)
        out["data"] = bytes(data)
        return out

    out["raw_hex"] = data.hex()
    return out

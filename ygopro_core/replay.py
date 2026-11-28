from __future__ import annotations

import datetime
import lzma
import re
import struct
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from .card_db import CardDatabase

REPLAY_ID_YRP1 = 0x31707279  # "yrp1"
REPLAY_ID_YRP2 = 0x32707279  # "yrp2"

REPLAY_COMPRESSED = 0x1
REPLAY_TAG = 0x2
REPLAY_DECODED = 0x4
REPLAY_SINGLE_MODE = 0x8
REPLAY_UNIFORM = 0x10

DUEL_TAG_MODE = 0x200
MAX_REPLAY_SIZE = 0x80000

BASE_HEADER_SIZE = 32      # sizeof(ReplayHeader)
EXTENDED_HEADER_SIZE = 80  # sizeof(ExtendedReplayHeader): 32 + 8*4 + 1 + 15


def sanitize_filename(name: str, fallback: str = "replay") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" ._")
    return cleaned[:120] if cleaned else fallback


def _decode_utf16_fixed(buf: bytes) -> str:
    chars: list[int] = []
    for i in range(0, len(buf) - 1, 2):
        code = buf[i] | (buf[i + 1] << 8)
        if code == 0:
            break
        chars.append(code)
    raw = b"".join(struct.pack("<H", c) for c in chars)
    return raw.decode("utf-16-le", errors="replace")


def _decompress_lzma_yrp(comp_data: bytes, props: bytes, datasize: int) -> bytes:
    if datasize == 0:
        return b""
    if datasize > MAX_REPLAY_SIZE:
        raise ValueError(f"Replay uncompressed datasize {datasize} exceeds MAX_REPLAY_SIZE ({MAX_REPLAY_SIZE}).")
    if len(props) < 5:
        raise ValueError("Replay LZMA props must be at least 5 bytes.")

    # Primary: standard LZMA_ALONE header = 5-byte props + uint64_le uncompressed size
    alone_header = props[:5] + struct.pack("<Q", datasize)
    try:
        out = lzma.decompress(alone_header + comp_data, format=lzma.FORMAT_ALONE)
        if len(out) >= datasize:
            return out[:datasize]
        return out
    except lzma.LZMAError:
        pass

    # Fallback: raw LZMA1 stream decoder using explicit lc/lp/pb + dict_size properties
    prop0 = props[0]
    if prop0 >= 9 * 5 * 5:
        raise ValueError(f"Invalid LZMA property byte 0x{prop0:02x}")
    lc = prop0 % 9
    rem = prop0 // 9
    lp = rem % 5
    pb = rem // 5
    (dict_size,) = struct.unpack_from("<I", props, 1)
    dict_size = max(dict_size, 4096)
    dec = lzma.LZMADecompressor(
        format=lzma.FORMAT_RAW,
        filters=[{"id": lzma.FILTER_LZMA1, "lc": lc, "lp": lp, "pb": pb, "dict_size": dict_size}],
    )
    out = dec.decompress(comp_data, max_length=datasize)
    return out


def decompress_yrp(raw_bytes: bytes) -> tuple[dict[str, Any], bytes]:
    if len(raw_bytes) < BASE_HEADER_SIZE:
        raise ValueError(f"Replay buffer too short ({len(raw_bytes)} bytes < {BASE_HEADER_SIZE}).")

    rid, version, flag, seed, datasize, start_time, props = struct.unpack_from("<6I8s", raw_bytes, 0)
    if rid == REPLAY_ID_YRP1:
        fmt = "yrp1"
        hdr_size = BASE_HEADER_SIZE
        seed_sequence: list[int] = []
        header_version = 0
    elif rid == REPLAY_ID_YRP2:
        fmt = "yrp2"
        if len(raw_bytes) < EXTENDED_HEADER_SIZE:
            raise ValueError(f"YRP2 replay buffer too short ({len(raw_bytes)} bytes < {EXTENDED_HEADER_SIZE}).")
        hdr_size = EXTENDED_HEADER_SIZE
        seed_sequence = list(struct.unpack_from("<8I", raw_bytes, BASE_HEADER_SIZE))
        header_version = raw_bytes[BASE_HEADER_SIZE + 32]
    else:
        raise ValueError(f"Unsupported replay magic 0x{rid:08x} (expected yrp1=0x31707279 or yrp2=0x32707279).")

    payload = raw_bytes[hdr_size:]
    compressed = bool(flag & REPLAY_COMPRESSED)
    if compressed:
        body = _decompress_lzma_yrp(payload, props, datasize)
    else:
        body = payload[:datasize] if datasize and datasize <= len(payload) else payload

    ts_iso: Optional[str] = None
    if start_time > 946684800:  # > 2000-01-01 UTC
        try:
            ts_iso = datetime.datetime.fromtimestamp(start_time, tz=datetime.timezone.utc).isoformat()
        except (OSError, OverflowError, ValueError):
            ts_iso = None

    header_info: dict[str, Any] = {
        "format": fmt,
        "id": rid,
        "version": version,
        "version_hex": f"0x{version:04x}",
        "flag": flag,
        "compressed": compressed,
        "is_tag": bool(flag & REPLAY_TAG),
        "is_single_mode": bool(flag & REPLAY_SINGLE_MODE),
        "is_uniform": bool(flag & REPLAY_UNIFORM),
        "seed": seed,
        "datasize": len(body),
        "compressed_size": len(payload) if compressed else len(body),
        "file_size": len(raw_bytes),
        "start_time": start_time,
        "start_time_utc": ts_iso,
        "props_hex": props.hex(),
    }
    if fmt == "yrp2":
        header_info["header_version"] = header_version
        header_info["seed_sequence"] = seed_sequence

    return header_info, body


def _summarize_ids(ids: list[int], db: Optional["CardDatabase"], include_desc: bool = False) -> list[dict[str, Any]]:
    counts: dict[int, int] = {}
    order: list[int] = []
    for cid in ids:
        if cid not in counts:
            counts[cid] = 0
            order.append(cid)
        counts[cid] += 1
    out: list[dict[str, Any]] = []
    for cid in order:
        if db is not None:
            entry = db.get_card(cid).to_summary(include_desc=include_desc)
        else:
            entry = {"id": cid, "name": f"Card#{cid}"}
        entry["count"] = counts[cid]
        out.append(entry)
    return out


def parse_yrp_bytes(
    raw_bytes: bytes,
    db: Optional["CardDatabase"] = None,
    include_responses: bool = False,
    include_card_desc: bool = False,
) -> dict[str, Any]:
    header, body = decompress_yrp(raw_bytes)
    pos = 0
    n = len(body)

    def _read(size: int) -> bytes:
        nonlocal pos
        if pos + size > n:
            raise EOFError(f"Unexpected EOF in replay body at offset {pos} (need {size}, remaining {n - pos}).")
        chunk = body[pos : pos + size]
        pos += size
        return chunk

    player_count = 4 if header["is_tag"] else 2
    players: list[str] = []
    for _ in range(player_count):
        players.append(_decode_utf16_fixed(_read(40)))

    start_lp, start_hand, draw_count, duel_flag = struct.unpack("<iiiI", _read(16))
    master_rule = (duel_flag >> 16) & 0xFF
    params = {
        "start_lp": start_lp,
        "start_hand": start_hand,
        "draw_count": draw_count,
        "duel_flag": duel_flag,
        "duel_flag_hex": f"0x{duel_flag:08x}",
        "master_rule": master_rule,
        "is_tag_duel": bool(duel_flag & DUEL_TAG_MODE),
    }

    script_name: Optional[str] = None
    decks: list[dict[str, Any]] = []

    if header["is_single_mode"]:
        (slen,) = struct.unpack("<H", _read(2))
        raw_script = _read(slen)
        script_name = raw_script.decode("utf-8", errors="replace").rstrip("\x00")
    else:
        for p_idx in range(player_count):
            (main_c,) = struct.unpack("<I", _read(4))
            if main_c > 256:
                raise ValueError(f"Unreasonable main deck count {main_c} for player {p_idx}")
            raw_main = list(struct.unpack(f"<{main_c}I", _read(4 * main_c))) if main_c else []

            (extra_c,) = struct.unpack("<I", _read(4))
            if extra_c > 256:
                raise ValueError(f"Unreasonable extra deck count {extra_c} for player {p_idx}")
            raw_extra = list(struct.unpack(f"<{extra_c}I", _read(4 * extra_c))) if extra_c else []

            # Match YGOPro Replay::SaveDeck ordering (reversed internal stack order)
            main_ids = list(reversed(raw_main))
            extra_ids = list(reversed(raw_extra))

            # Replay::GetDeckPlayer swaps index 2 and 3 in Tag mode
            owner_idx = 3 if p_idx == 2 else (2 if p_idx == 3 else p_idx)
            owner_name = players[owner_idx] if owner_idx < len(players) else f"Player{owner_idx}"
            decks.append({
                "deck_slot": p_idx,
                "player_index": owner_idx,
                "player_name": owner_name,
                "main_count": len(main_ids),
                "extra_count": len(extra_ids),
                "main_ids": main_ids,
                "extra_ids": extra_ids,
                "main": _summarize_ids(main_ids, db, include_desc=include_card_desc),
                "extra": _summarize_ids(extra_ids, db, include_desc=include_card_desc),
            })

    responses: list[dict[str, Any]] = []
    response_count = 0
    truncated_tail = False
    while pos < n:
        resp_len = body[pos]
        pos += 1
        if pos + resp_len > n:
            truncated_tail = True
            break
        resp_bytes = body[pos : pos + resp_len]
        pos += resp_len
        response_count += 1
        if include_responses:
            entry: dict[str, Any] = {
                "step": response_count,
                "length": resp_len,
                "hex": resp_bytes.hex(),
            }
            if resp_len == 4:
                (entry["int32"],) = struct.unpack("<i", resp_bytes)
            responses.append(entry)

    result: dict[str, Any] = {
        "header": header,
        "players": players,
        "params": params,
        "decks": decks,
        "response_count": response_count,
        "truncated_tail": truncated_tail,
    }
    if script_name is not None:
        result["script_name"] = script_name
    if include_responses:
        result["responses"] = responses
    return result


def parse_yrp_file(
    replay_name_or_path: str | Path,
    replay_dir: Optional[Path] = None,
    db: Optional["CardDatabase"] = None,
    include_responses: bool = False,
    include_card_desc: bool = False,
) -> dict[str, Any]:
    p = Path(replay_name_or_path)
    if not p.is_file() and replay_dir is not None:
        cand1 = replay_dir / f"{replay_name_or_path}.yrp"
        cand2 = replay_dir / str(replay_name_or_path)
        if cand1.is_file():
            p = cand1
        elif cand2.is_file():
            p = cand2
    if not p.is_file():
        raise FileNotFoundError(f"Replay file not found: {replay_name_or_path}")

    raw_bytes = p.read_bytes()
    parsed = parse_yrp_bytes(
        raw_bytes,
        db=db,
        include_responses=include_responses,
        include_card_desc=include_card_desc,
    )
    parsed["path"] = str(p.resolve())
    parsed["filename"] = p.name
    return parsed


def save_yrp_bytes(
    raw_bytes: bytes,
    replay_dir: Path,
    filename: Optional[str] = None,
    players: Optional[list[str]] = None,
    game_number: int = 1,
    update_last_replay: bool = True,
) -> Path:
    replay_dir.mkdir(parents=True, exist_ok=True)
    if filename:
        stem = filename[:-4] if filename.lower().endswith(".yrp") else filename
        safe_name = f"{sanitize_filename(stem)}.yrp"
    else:
        now_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        if players and len(players) >= 2:
            vs = f"{sanitize_filename(players[0], 'P1')}_vs_{sanitize_filename(players[1], 'P2')}"
        else:
            vs = "duel"
        suffix = f"_g{game_number}" if game_number > 1 else ""
        safe_name = f"{now_str}_{vs}{suffix}.yrp"

    out_path = replay_dir / safe_name
    out_path.write_bytes(raw_bytes)

    if update_last_replay and safe_name != "_LastReplay.yrp":
        try:
            (replay_dir / "_LastReplay.yrp").write_bytes(raw_bytes)
        except OSError:
            pass

    return out_path


def list_yrp_files(
    replay_dir: Path,
    db: Optional["CardDatabase"] = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    if not replay_dir.is_dir():
        return []
    files = sorted(
        (p for p in replay_dir.iterdir() if p.is_file() and p.suffix.lower() == ".yrp"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    out: list[dict[str, Any]] = []
    for p in files[: max(1, limit)]:
        st = p.stat()
        item: dict[str, Any] = {
            "filename": p.name,
            "path": str(p.resolve()),
            "size_bytes": st.st_size,
            "modified_at": datetime.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        }
        try:
            parsed = parse_yrp_bytes(p.read_bytes(), db=db, include_responses=False)
            item["format"] = parsed["header"]["format"]
            item["version_hex"] = parsed["header"]["version_hex"]
            item["players"] = parsed["players"]
            item["master_rule"] = parsed["params"]["master_rule"]
            item["response_count"] = parsed["response_count"]
            item["decks"] = [
                {
                    "player_name": d["player_name"],
                    "main_count": d["main_count"],
                    "extra_count": d["extra_count"],
                }
                for d in parsed["decks"]
            ]
        except Exception as exc:
            item["parse_error"] = str(exc)
        out.append(item)
    return out

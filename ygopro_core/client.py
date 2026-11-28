from __future__ import annotations

import os
import random
import socket
import struct
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .card_db import CardDatabase
from .duel_state import DuelState
from .enums import CLIENT_VERSION, CtosMessage, GameMessage, StocMessage
from .protocol import (
    build_ctos_chat,
    build_ctos_external_address,
    build_ctos_hand_result,
    build_ctos_join_game,
    build_ctos_kick,
    build_ctos_player_info,
    build_ctos_response,
    build_ctos_simple,
    build_ctos_tp_result,
    build_ctos_update_deck,
    parse_game_message,
    parse_stoc_packet,
    read_packet_from_socket,
)
from .replay import list_yrp_files, parse_yrp_bytes, parse_yrp_file, save_yrp_bytes


class YgoProClient:
    def __init__(self, db: CardDatabase):
        self.db = db
        self.db.load()
        self.state = DuelState(self.db)

        self._sock: Optional[socket.socket] = None
        self._recv_thread: Optional[threading.Thread] = None
        self._send_lock = threading.Lock()
        self._cond = threading.Condition()
        self._stop_flag = False

        # Config flags
        self.auto_trivial = True
        self.auto_random_rps = True
        self.auto_select_tp = False
        self.auto_pass_chain = False
        self.auto_forced_chain = False
        self.auto_start = True
        self.auto_save_replay = True
        self.auto_reconcile = os.environ.get("YGO_AUTO_RECONCILE", "1").strip().lower() not in ("0", "false", "no", "off")
        self.compact_state = os.environ.get("YGO_COMPACT_STATE", "").strip().lower() in ("1", "true", "yes", "on")
        self._last_event_cursor = 0

        self.current_deck: Optional[dict[str, list[int]]] = None
        self._raw_replays: list[bytes] = []
        self._self_ready = False
        self._start_sent = False

    @property
    def replay_dir(self) -> Path:
        return self.db.base_dir / "replay"

    def configure(
        self,
        auto_trivial: Optional[bool] = None,
        auto_random_rps: Optional[bool] = None,
        auto_select_tp: Optional[bool] = None,
        auto_rps: Optional[bool] = None,
        auto_pass_chain: Optional[bool] = None,
        auto_forced_chain: Optional[bool] = None,
        auto_save_replay: Optional[bool] = None,
        auto_reconcile: Optional[bool] = None,
        compact_state: Optional[bool] = None,
    ) -> dict[str, bool]:
        with self._cond:
            if auto_trivial is not None:
                self.auto_trivial = bool(auto_trivial)
            if auto_random_rps is not None:
                self.auto_random_rps = bool(auto_random_rps)
            if auto_select_tp is not None:
                self.auto_select_tp = bool(auto_select_tp)
            if auto_rps is not None:
                self.auto_random_rps = bool(auto_rps)
                self.auto_select_tp = bool(auto_rps)
            if auto_pass_chain is not None:
                self.auto_pass_chain = bool(auto_pass_chain)
            if auto_forced_chain is not None:
                self.auto_forced_chain = bool(auto_forced_chain)
            if auto_save_replay is not None:
                self.auto_save_replay = bool(auto_save_replay)
            if auto_reconcile is not None:
                self.auto_reconcile = bool(auto_reconcile)
            if compact_state is not None:
                self.compact_state = bool(compact_state)
            return {
                "auto_trivial": self.auto_trivial,
                "auto_random_rps": self.auto_random_rps,
                "auto_select_tp": self.auto_select_tp,
                "auto_pass_chain": self.auto_pass_chain,
                "auto_forced_chain": self.auto_forced_chain,
                "auto_save_replay": self.auto_save_replay,
                "auto_reconcile": self.auto_reconcile,
                "compact_state": self.compact_state,
            }

    def _snapshot_locked(
        self,
        since_event_id: Optional[int] = None,
        include_desc: bool = False,
        compact: Optional[bool] = None,
    ) -> dict[str, Any]:
        eff_since = self._last_event_cursor if since_event_id is None else int(since_event_id)
        use_compact = self.compact_state if compact is None else bool(compact)
        snap = self.state.snapshot(since_event_id=eff_since, include_desc=include_desc, compact=use_compact)
        self._last_event_cursor = self.state._event_seq
        return snap

    def get_state(
        self,
        since_event_id: Optional[int] = None,
        include_desc: bool = False,
        compact: Optional[bool] = None,
    ) -> dict[str, Any]:
        with self._cond:
            return self._snapshot_locked(since_event_id=since_event_id, include_desc=include_desc, compact=compact)

    def _send_raw(self, data: bytes) -> None:
        with self._send_lock:
            if not self._sock:
                raise ConnectionError("Not connected to server.")
            self._sock.sendall(data)

    def disconnect(self) -> None:
        self._stop_flag = True
        sock = self._sock
        self._sock = None
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        with self._cond:
            self.state.connected = False
            if self.state.stage not in ("ended", "disconnected"):
                self.state.stage = "disconnected"
            self._cond.notify_all()
        if self._recv_thread and self._recv_thread.is_alive() and threading.current_thread() is not self._recv_thread:
            self._recv_thread.join(timeout=2.0)

    def connect(
        self,
        host: str,
        port: int = 233,
        player_name: str = "PiAgent",
        password: str = "",
        deck_name_or_path: Optional[str] = None,
        deck_dict: Optional[dict[str, list[int]]] = None,
        auto_ready: bool = True,
        auto_start: bool = True,
        timeout_sec: float = 8.0,
    ) -> dict[str, Any]:
        self.disconnect()
        self.state.reset_all()
        self._raw_replays.clear()
        self._last_event_cursor = 0
        self._stop_flag = False
        self._self_ready = False
        self._start_sent = False
        self.auto_start = bool(auto_start)

        if deck_dict is not None:
            self.current_deck = {
                "main": list(deck_dict.get("main", [])),
                "extra": list(deck_dict.get("extra", [])),
                "side": list(deck_dict.get("side", [])),
            }
        elif deck_name_or_path:
            loaded = self.db.load_deck(deck_name_or_path)
            self.current_deck = {"main": loaded["main"], "extra": loaded["extra"], "side": loaded["side"]}

        sock = socket.create_connection((host, int(port)), timeout=timeout_sec)
        sock.settimeout(None)
        self._sock = sock
        with self._cond:
            self.state.connected = True

        self._recv_thread = threading.Thread(target=self._recv_loop, name="ygopro-recv", daemon=True)
        self._recv_thread.start()

        # Sequential handshake (matching YGOPro2 TcpHelper.join)
        self._send_raw(build_ctos_external_address(host))
        self._send_raw(build_ctos_player_info(player_name))
        self._send_raw(build_ctos_join_game(password=password, version=CLIENT_VERSION, gameid=0))

        # Wait for lobby join or error
        deadline = time.monotonic() + timeout_sec
        with self._cond:
            while self.state.stage == "disconnected" and self.state.connected and not self.state.last_error:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                self._cond.wait(timeout=rem)

        if self.state.stage == "lobby" and self.current_deck and self.current_deck["main"]:
            self._send_raw(build_ctos_update_deck(
                self.current_deck["main"],
                self.current_deck["extra"],
                self.current_deck["side"],
            ))
            if auto_ready:
                self._self_ready = True
                self._send_raw(build_ctos_simple(CtosMessage.HS_READY))
                if auto_start:
                    time.sleep(0.2)
                    with self._cond:
                        can_start = self._can_auto_start_locked()
                        if can_start:
                            self._start_sent = True
                    if can_start:
                        self._send_raw(build_ctos_simple(CtosMessage.HS_START))

        with self._cond:
            return self._snapshot_locked(since_event_id=0)

    def lobby_action(
        self,
        action: str,
        deck_name_or_path: Optional[str] = None,
        deck_dict: Optional[dict[str, list[int]]] = None,
        kick_slot: Optional[int] = None,
    ) -> dict[str, Any]:
        act = action.lower().strip()
        if act == "update_deck":
            if deck_dict is not None:
                self.current_deck = {
                    "main": list(deck_dict.get("main", [])),
                    "extra": list(deck_dict.get("extra", [])),
                    "side": list(deck_dict.get("side", [])),
                }
            elif deck_name_or_path:
                loaded = self.db.load_deck(deck_name_or_path)
                self.current_deck = {"main": loaded["main"], "extra": loaded["extra"], "side": loaded["side"]}
            if not self.current_deck or not self.current_deck["main"]:
                raise ValueError("No valid deck provided.")
            if self.state.stage == "side_decking":
                self.state.pending_prompt = None
            self._send_raw(build_ctos_update_deck(
                self.current_deck["main"],
                self.current_deck["extra"],
                self.current_deck["side"],
            ))
        elif act == "ready":
            with self._cond:
                self.state.last_error = None
            if self.current_deck and self.current_deck["main"]:
                self._send_raw(build_ctos_update_deck(
                    self.current_deck["main"],
                    self.current_deck["extra"],
                    self.current_deck["side"],
                ))
            self._self_ready = True
            self._send_raw(build_ctos_simple(CtosMessage.HS_READY))
        elif act == "not_ready":
            self._self_ready = False
            self._send_raw(build_ctos_simple(CtosMessage.HS_NOT_READY))
        elif act == "to_duelist":
            self._send_raw(build_ctos_simple(CtosMessage.HS_TO_DUELIST))
        elif act == "to_observer":
            self._send_raw(build_ctos_simple(CtosMessage.HS_TO_OBSERVER))
        elif act == "start":
            self._send_raw(build_ctos_simple(CtosMessage.HS_START))
        elif act == "kick":
            if kick_slot is None:
                raise ValueError("kick requires kick_slot (0..3)")
            self._send_raw(build_ctos_kick(int(kick_slot)))
        else:
            raise ValueError(f"Unknown lobby action '{action}'.")

        time.sleep(0.25)
        with self._cond:
            return self._snapshot_locked()

    def send_chat(self, text: str) -> None:
        self._send_raw(build_ctos_chat(text))

    def surrender(
        self,
        wait: bool = True,
        timeout_sec: float = 15.0,
        save_replay_name: Optional[str] = None,
        forfeit_match: bool = False,
    ) -> dict[str, Any]:
        with self._cond:
            since_id = self.state._event_seq
            if not self.state.connected or self._sock is None:
                raise ConnectionError("Not connected to any YGOPro server.")
            if self.state.stage == "side_decking" and forfeit_match:
                self.state.add_event("surrender", "Forfeiting BO3 match during side-decking")
                need_disconnect_only = True
            elif self.state.stage in ("lobby", "ended", "disconnected"):
                raise ValueError(f"Cannot surrender while in stage '{self.state.stage}'.")
            else:
                need_disconnect_only = False
                prev_games = len(self.state.match_score["game_results"])
                prev_replays = len(self._raw_replays)
                self.state.add_event("surrender", f"Sent surrender request (turn={self.state.turn})")

        if need_disconnect_only:
            self.disconnect()
            with self._cond:
                snap = self._snapshot_locked(since_event_id=since_id)
            snap["surrendered"] = True
            snap["match_forfeited"] = True
            return snap

        self._send_raw(build_ctos_simple(CtosMessage.SURRENDER))

        surrendered = False
        if wait:
            deadline = time.monotonic() + max(0.2, min(float(timeout_sec), 60.0))
            with self._cond:
                while True:
                    game_ended = len(self.state.match_score["game_results"]) > prev_games
                    stage_done = self.state.stage in ("ended", "side_decking", "disconnected") or not self.state.connected
                    if stage_done:
                        surrendered = game_ended or self.state.stage in ("ended", "side_decking")
                        break
                    if game_ended:
                        # Wait briefly for STOC_REPLAY and STOC_DUEL_END / STOC_CHANGE_SIDE right after MSG_WIN
                        grace_end = min(deadline, time.monotonic() + 1.0)
                        while self.state.stage == "dueling" and len(self._raw_replays) == prev_replays:
                            rem_g = grace_end - time.monotonic()
                            if rem_g <= 0:
                                break
                            self._cond.wait(timeout=rem_g)
                        surrendered = True
                        break
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        break
                    self._cond.wait(timeout=rem)

        saved_custom_path: Optional[str] = None
        if surrendered and save_replay_name and self._raw_replays:
            p = save_yrp_bytes(
                self._raw_replays[-1],
                replay_dir=self.replay_dir,
                filename=save_replay_name,
                update_last_replay=False,
            )
            saved_custom_path = str(p.resolve())

        if forfeit_match and self.state.room_mode == 1 and self.state.stage not in ("ended", "disconnected"):
            self.disconnect()

        with self._cond:
            if surrendered and self.state.stage == "ended":
                self.state.pending_prompt = None
            snap = self._snapshot_locked(since_event_id=since_id)

        snap["surrendered"] = surrendered
        if forfeit_match:
            snap["match_forfeited"] = True
        if saved_custom_path:
            snap["saved_replay_path"] = saved_custom_path
        return snap

    def save_replay(self, filename: Optional[str] = None, game_index: int = -1) -> dict[str, Any]:
        with self._cond:
            if not self._raw_replays:
                raise ValueError("No replay captured in the current session yet.")
            idx = game_index if game_index >= 0 else len(self._raw_replays) + game_index
            if idx < 0 or idx >= len(self._raw_replays):
                raise ValueError(f"Invalid replay game_index {game_index} (available: {len(self._raw_replays)}).")
            raw = self._raw_replays[idx]
            meta = self.state.replays[idx] if idx < len(self.state.replays) else None

        players = meta.get("players") if meta else None
        gnum = meta.get("game_number", idx + 1) if meta else (idx + 1)
        out_path = save_yrp_bytes(
            raw,
            replay_dir=self.replay_dir,
            filename=filename,
            players=players,
            game_number=gnum,
            update_last_replay=True,
        )
        parsed = parse_yrp_bytes(raw, db=self.db, include_responses=False)
        return {
            "saved_path": str(out_path.resolve()),
            "filename": out_path.name,
            "size_bytes": len(raw),
            "format": parsed["header"]["format"],
            "players": parsed["players"],
            "response_count": parsed["response_count"],
        }

    def list_replays(self, limit: int = 30) -> dict[str, Any]:
        with self._cond:
            session_replays = list(self.state.replays)
        files = list_yrp_files(self.replay_dir, db=self.db, limit=limit)
        return {
            "replay_dir": str(self.replay_dir.resolve()),
            "session_replay_count": len(session_replays),
            "session_replays": session_replays,
            "saved_files_count": len(files),
            "saved_files": files,
        }

    def parse_replay(
        self,
        replay_name_or_path: str,
        include_responses: bool = False,
        include_card_desc: bool = False,
        export_deck_player: Optional[int] = None,
        save_deck_name: Optional[str] = None,
    ) -> dict[str, Any]:
        parsed = parse_yrp_file(
            replay_name_or_path,
            replay_dir=self.replay_dir,
            db=self.db,
            include_responses=include_responses,
            include_card_desc=include_card_desc,
        )
        if export_deck_player is not None:
            target = next((d for d in parsed["decks"] if d["player_index"] == int(export_deck_player)), None)
            if target is None:
                raise ValueError(f"Player index {export_deck_player} not found in replay decks.")
            dname = save_deck_name or f"replay_{parsed['filename'][:-4]}_p{export_deck_player}"
            saved_ydk = self.db.save_deck(
                dname,
                target["main_ids"],
                target["extra_ids"],
                [],
                created_by=f"ygopro-mcp replay ({parsed['filename']})",
            )
            parsed["exported_deck"] = {
                "player_index": target["player_index"],
                "player_name": target["player_name"],
                "saved_ydk_path": saved_ydk,
                "main_count": target["main_count"],
                "extra_count": target["extra_count"],
            }
        return parsed

    def wait_for_prompt(
        self,
        timeout_sec: float = 30.0,
        since_event_id: Optional[int] = None,
        compact: Optional[bool] = None,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + max(0.1, min(timeout_sec, 120.0))
        with self._cond:
            while True:
                if self.state.pending_prompt is not None:
                    break
                if self.state.stage in ("ended", "disconnected"):
                    break
                if not self.state.connected:
                    break
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                self._cond.wait(timeout=rem)
            return self._snapshot_locked(since_event_id=since_event_id, compact=compact)

    def _resolve_card_in_pool(self, ident: Any, pool: list[int], pool_label: str) -> int:
        if isinstance(ident, int):
            if ident in pool:
                return ident
            raise ValueError(f"Card ID {ident} is not in current {pool_label}.")
        if isinstance(ident, str):
            s = ident.strip()
            if s.isdigit():
                cid = int(s)
                if cid in pool:
                    return cid
                raise ValueError(f"Card ID {cid} is not in current {pool_label}.")
            low = s.lower()
            exact = [cid for cid in pool if self.db.get_card(cid).name.lower() == low]
            if exact:
                return exact[0]
            partial = [cid for cid in pool if low in self.db.get_card(cid).name.lower()]
            if len(partial) == 1 or (partial and len({self.db.get_card(x).name for x in partial}) == 1):
                return partial[0]
            if partial:
                names = sorted({f"{self.db.get_card(x).name}({x})" for x in partial})
                raise ValueError(f"Ambiguous card name '{ident}' in {pool_label}: {names}")
            raise ValueError(f"Card '{ident}' not found in current {pool_label}.")
        raise ValueError(f"Unsupported card identifier '{ident}' (expected int ID or str name).")

    def _summarize_deck_zone(self, ids: list[int]) -> list[dict[str, Any]]:
        counts: dict[int, int] = {}
        order: list[int] = []
        for cid in ids:
            if cid not in counts:
                counts[cid] = 0
                order.append(cid)
            counts[cid] += 1
        out = []
        for cid in order:
            s = self.db.get_card(cid).to_summary(include_desc=True)
            s["count"] = counts[cid]
            out.append(s)
        return out

    def _build_side_deck_from_action(self, action: dict[str, Any]) -> dict[str, list[int]]:
        if not self.current_deck:
            raise ValueError("No current_deck available for side decking.")
        cur_main = list(self.current_deck["main"])
        cur_extra = list(self.current_deck["extra"])
        cur_side = list(self.current_deck["side"])

        if action.get("keep_deck"):
            return {"main": cur_main, "extra": cur_extra, "side": cur_side}

        swap_list: list[dict[str, Any]] = []
        if "swaps" in action:
            swap_list = list(action["swaps"])
        elif "swap_out" in action and "swap_in" in action:
            s_out = action["swap_out"]
            s_in = action["swap_in"]
            if not isinstance(s_out, list) or not isinstance(s_in, list) or len(s_out) != len(s_in):
                raise ValueError("swap_out and swap_in must be lists of the same length.")
            for o, i in zip(s_out, s_in):
                swap_list.append({"out": o, "in": i, "count": 1})

        if swap_list:
            new_main = list(cur_main)
            new_extra = list(cur_extra)
            new_side = list(cur_side)
            for sw in swap_list:
                cnt = int(sw.get("count", 1))
                if cnt < 1:
                    raise ValueError(f"Swap count must be >= 1, got {cnt}.")
                out_ident = sw.get("out_id", sw.get("out_name", sw.get("out")))
                in_ident = sw.get("in_id", sw.get("in_name", sw.get("in")))
                zone = sw.get("out_zone")
                for _ in range(cnt):
                    in_id = self._resolve_card_in_pool(in_ident, new_side, "side deck")
                    if zone is not None:
                        z = str(zone).lower()
                        if z == "main":
                            out_id = self._resolve_card_in_pool(out_ident, new_main, "main deck")
                            new_main.remove(out_id)
                            new_main.append(in_id)
                        elif z == "extra":
                            out_id = self._resolve_card_in_pool(out_ident, new_extra, "extra deck")
                            new_extra.remove(out_id)
                            new_extra.append(in_id)
                        else:
                            raise ValueError(f"out_zone must be 'main' or 'extra', got '{zone}'.")
                    else:
                        # Auto-detect main vs extra (and check card type matches Extra vs Main)
                        in_card = self.db.get_card(in_id)
                        in_is_extra = bool(in_card.type & (0x40 | 0x2000 | 0x800000 | 0x4000000))  # Fusion/Synchro/Xyz/Link
                        if in_is_extra:
                            out_id = self._resolve_card_in_pool(out_ident, new_extra, "extra deck")
                            new_extra.remove(out_id)
                            new_extra.append(in_id)
                        else:
                            out_id = self._resolve_card_in_pool(out_ident, new_main, "main deck")
                            new_main.remove(out_id)
                            new_main.append(in_id)
                    new_side.remove(in_id)
                    new_side.append(out_id)
            return {"main": new_main, "extra": new_extra, "side": new_side}

        if "deck_dict" in action:
            dd = action["deck_dict"]
            new_deck = {
                "main": list(dd.get("main", [])),
                "extra": list(dd.get("extra", [])),
                "side": list(dd.get("side", [])),
            }
        elif "deck_name_or_path" in action:
            loaded = self.db.load_deck(action["deck_name_or_path"])
            new_deck = {"main": loaded["main"], "extra": loaded["extra"], "side": loaded["side"]}
        else:
            raise ValueError(
                "ChangeSide requires keep_deck=true, swaps=[...], swap_out/swap_in=[...], deck_dict={...}, or deck_name_or_path."
            )

        if len(new_deck["main"]) != len(cur_main) or len(new_deck["extra"]) != len(cur_extra) or len(new_deck["side"]) != len(cur_side):
            raise ValueError(
                f"Side deck counts must stay unchanged: expected main={len(cur_main)}, extra={len(cur_extra)}, side={len(cur_side)}."
            )
        if sorted(new_deck["main"] + new_deck["extra"] + new_deck["side"]) != sorted(cur_main + cur_extra + cur_side):
            raise ValueError("Side-decked card pool must match original main+extra+side multiset.")
        return new_deck

    def act(self, action: dict[str, Any], wait: bool = True, timeout_sec: float = 30.0) -> dict[str, Any]:
        if isinstance(action, dict) and (action.get("surrender") is True or action.get("action") == "surrender"):
            return self.surrender(
                wait=wait,
                timeout_sec=timeout_sec,
                save_replay_name=action.get("save_replay_name"),
                forfeit_match=bool(action.get("forfeit_match", False)),
            )
        with self._cond:
            since_id = self.state._event_seq
            p = self.state.pending_prompt
            if p and p.get("prompt_type") == "ChangeSide":
                new_deck = self._build_side_deck_from_action(action)
                self.current_deck = new_deck
                self.state.pending_prompt = None
                self.state.last_error = None
                self.state.add_event("side_submit", "Submitted side-decked list")
                kind = "update_deck"
                payload = build_ctos_update_deck(new_deck["main"], new_deck["extra"], new_deck["side"])
            else:
                kind, payload = self.state.build_and_validate_response(action)
                self.state.pending_prompt = None
                self.state.last_error = None

        if kind == "hand":
            self._send_raw(build_ctos_hand_result(payload[0]))
        elif kind == "tp":
            self._send_raw(build_ctos_tp_result(payload[0] == 1))
        elif kind == "response":
            self._send_raw(build_ctos_response(payload))
        elif kind == "update_deck":
            self._send_raw(payload)
        else:
            raise ValueError(f"Unknown response kind {kind}")

        if wait:
            return self.wait_for_prompt(timeout_sec=timeout_sec, since_event_id=since_id)
        with self._cond:
            return self._snapshot_locked(since_event_id=since_id)

    def act_batch(
        self,
        actions: list[dict[str, Any]],
        stop_on_opponent_chain: bool = True,
        wait_after: bool = True,
        step_timeout_sec: float = 15.0,
    ) -> dict[str, Any]:
        if not isinstance(actions, list) or not actions:
            raise ValueError("actions must be a non-empty list of action objects.")

        with self._cond:
            since_id = self.state._event_seq

        executed = 0
        status = "completed"
        stop_reason: Optional[str] = None

        for idx, action in enumerate(actions):
            self.wait_for_prompt(timeout_sec=step_timeout_sec, since_event_id=since_id)

            with self._cond:
                if self.state.stage in ("ended", "disconnected") or not self.state.connected:
                    status = f"stopped_stage_{self.state.stage}"
                    stop_reason = f"Stage became {self.state.stage}"
                    break
                p = self.state.pending_prompt
                if p is None:
                    status = "timeout_waiting_prompt"
                    stop_reason = f"Timed out waiting for prompt before step {idx}"
                    break

                ptype = p.get("prompt_type")
                is_chain_action = isinstance(action, dict) and ("pass_chain" in action or "index" in action)
                if (
                    stop_on_opponent_chain
                    and ptype == "SelectChain"
                    and any(
                        (ch.controller == 1 if hasattr(ch, "controller") else ch.get("controller") == "opponent")
                        for ch in self.state.chains
                    )
                    and not is_chain_action
                ):
                    status = "interrupted_by_opponent_chain"
                    stop_reason = "Opponent activated a chain; returning control at SelectChain."
                    break

                try:
                    if ptype == "ChangeSide":
                        new_deck = self._build_side_deck_from_action(action)
                        self.current_deck = new_deck
                        self.state.pending_prompt = None
                        self.state.last_error = None
                        self.state.add_event("side_submit", "Submitted side-decked list")
                        kind = "update_deck"
                        payload = build_ctos_update_deck(new_deck["main"], new_deck["extra"], new_deck["side"])
                    else:
                        kind, payload = self.state.build_and_validate_response(action)
                        self.state.pending_prompt = None
                        self.state.last_error = None
                except Exception as exc:
                    status = "stopped_on_mismatch"
                    stop_reason = f"Step {idx} ({ptype}) rejected action {action}: {exc}"
                    break

            if kind == "hand":
                self._send_raw(build_ctos_hand_result(payload[0]))
            elif kind == "tp":
                self._send_raw(build_ctos_tp_result(payload[0] == 1))
            elif kind == "response":
                self._send_raw(build_ctos_response(payload))
            elif kind == "update_deck":
                self._send_raw(payload)
            else:
                raise ValueError(f"Unknown response kind {kind}")
            executed += 1

        if status == "completed" and wait_after:
            snap = self.wait_for_prompt(timeout_sec=step_timeout_sec, since_event_id=since_id)
        else:
            with self._cond:
                snap = self._snapshot_locked(since_event_id=since_id)

        snap["batch_executed"] = executed
        snap["batch_total"] = len(actions)
        snap["batch_status"] = status
        if stop_reason:
            snap["batch_stop_reason"] = stop_reason
        return snap

    # ---------- Receiver Loop ----------

    def _recv_loop(self) -> None:
        try:
            while not self._stop_flag and self._sock is not None:
                msg_id, payload = read_packet_from_socket(self._sock)
                parsed = parse_stoc_packet(msg_id, payload)
                auto_packets: list[bytes] = []

                with self._cond:
                    stoc = parsed.get("stoc")
                    if stoc == StocMessage.TIME_LIMIT:
                        auto_packets.append(build_ctos_simple(CtosMessage.TIME_CONFIRM))

                    if stoc == StocMessage.GAME_MSG:
                        gm_id = parsed["game_msg"]
                        gm_parsed = parse_game_message(gm_id, parsed["data"])
                        if gm_id == GameMessage.SIBYL_REPLAY and gm_parsed.get("data"):
                            self._handle_replay_bytes_locked(gm_parsed["data"])
                        else:
                            self.state.handle_game_message(gm_id, gm_parsed)
                    elif stoc == StocMessage.REPLAY and parsed.get("data"):
                        self._handle_replay_bytes_locked(parsed["data"])
                    else:
                        self.state.handle_stoc(parsed)
                        if stoc == StocMessage.CHANGE_SIDE and self.state.pending_prompt and self.current_deck:
                            self.state.pending_prompt["current_deck"] = {
                                "main_count": len(self.current_deck["main"]),
                                "extra_count": len(self.current_deck["extra"]),
                                "side_count": len(self.current_deck["side"]),
                                "main": self._summarize_deck_zone(self.current_deck["main"]),
                                "extra": self._summarize_deck_zone(self.current_deck["extra"]),
                                "side": self._summarize_deck_zone(self.current_deck["side"]),
                            }
                        elif stoc == StocMessage.ERROR_MSG and parsed.get("error_type") == 3 and self.state.stage == "side_decking":
                            self.state.pending_prompt = {
                                "prompt_type": "ChangeSide",
                                "match_score": dict(self.state.match_score),
                                "opponent_seen_cards": [c.to_summary(include_desc=True) for c in self.state.opponent_seen_cards.values()],
                                "instructions": "SideError: previous side deck rejected; re-submit with keep_deck=true or valid swaps.",
                            }
                            if self.current_deck:
                                self.state.pending_prompt["current_deck"] = {
                                    "main_count": len(self.current_deck["main"]),
                                    "extra_count": len(self.current_deck["extra"]),
                                    "side_count": len(self.current_deck["side"]),
                                    "main": self._summarize_deck_zone(self.current_deck["main"]),
                                    "extra": self._summarize_deck_zone(self.current_deck["extra"]),
                                    "side": self._summarize_deck_zone(self.current_deck["side"]),
                                }

                    if self._can_auto_start_locked():
                        self._start_sent = True
                        auto_packets.append(build_ctos_simple(CtosMessage.HS_START))

                    # Auto-handle trivial/configured prompts
                    auto_pkt = self._maybe_auto_respond_locked()
                    if auto_pkt is not None:
                        auto_packets.append(auto_pkt)

                    self._cond.notify_all()

                for pkt in auto_packets:
                    try:
                        self._send_raw(pkt)
                    except OSError:
                        break
        except (EOFError, OSError) as exc:
            if not self._stop_flag:
                with self._cond:
                    self.state.connected = False
                    if self.state.stage != "ended":
                        self.state.stage = "disconnected"
                    self.state.add_event("disconnected", f"Connection closed: {exc}")
                    self._cond.notify_all()
        except Exception as exc:
            with self._cond:
                self.state.last_error = f"Receiver error: {exc}"
                self.state.add_event("error", self.state.last_error)
                self._cond.notify_all()

    def _can_auto_start_locked(self) -> bool:
        if self._start_sent or not self.auto_start or self.state.stage != "lobby" or not self.state.is_host:
            return False
        req = 4 if self.state.room_mode == 2 else 2
        if len(self.state.players) < req:
            return False
        if not self.state.players.get(self.state.self_slot, {}).get("ready"):
            return False
        return all(p.get("ready") for p in self.state.players.values())

    def _maybe_auto_respond_locked(self) -> Optional[bytes]:
        p = self.state.pending_prompt
        if not p:
            return None
        ptype = p["prompt_type"]

        if self.auto_random_rps and ptype == "SelectHand":
            ch = random.choice([1, 2, 3])
            self.state.pending_prompt = None
            self.state.add_event("auto_act", f"Auto random RPS choice={ch}")
            return build_ctos_hand_result(ch)

        if self.auto_random_rps and ptype == "RockPaperScissors":
            ch = random.choice([1, 2, 3])
            self.state.pending_prompt = None
            self.state.add_event("auto_act", f"Auto random in-duel RPS choice={ch}")
            return build_ctos_response(struct.pack("<i", ch))

        if self.auto_select_tp and ptype == "SelectTp":
            self.state.pending_prompt = None
            self.state.add_event("auto_act", "Auto SelectTp go_first=True")
            return build_ctos_tp_result(True)

        if self.auto_trivial and ptype == "SelectOption" and len(p["options"]) == 1:
            self.state.pending_prompt = None
            self.state.add_event("auto_act", "Auto SelectOption index=0 (only 1 option)")
            return build_ctos_response(struct.pack("<i", 0))

        if self.auto_trivial and ptype == "SelectPosition" and len(p["options"]) == 1:
            pos = p["options"][0]["position"]
            self.state.pending_prompt = None
            self.state.add_event("auto_act", f"Auto SelectPosition position={pos} (only 1 option)")
            return build_ctos_response(struct.pack("<i", pos))

        if ptype == "SelectChain":
            if len(p["chains"]) == 0:
                self.state.pending_prompt = None
                return build_ctos_response(struct.pack("<i", -1))
            if self.auto_pass_chain and not p["has_forced"]:
                self.state.pending_prompt = None
                self.state.add_event("auto_act", "Auto pass SelectChain")
                return build_ctos_response(struct.pack("<i", -1))
            if self.auto_forced_chain and p["has_forced"]:
                for ch in p["chains"]:
                    if ch["forced"]:
                        self.state.pending_prompt = None
                        self.state.add_event("auto_act", f"Auto forced SelectChain index={ch['index']}")
                        return build_ctos_response(struct.pack("<i", ch["index"]))

        return None

    def _handle_replay_bytes_locked(self, raw_bytes: bytes) -> None:
        self._raw_replays.append(raw_bytes)
        gnum = max(1, self.state.match_score.get("game_number", 1))
        summary: dict[str, Any] = {
            "game_number": gnum,
            "size_bytes": len(raw_bytes),
        }
        players: Optional[list[str]] = None
        replay_deck_ids: list[int] = []
        try:
            parsed = parse_yrp_bytes(raw_bytes, db=self.db, include_responses=False)
            players = parsed["players"]
            for d in parsed["decks"]:
                replay_deck_ids.extend(d.get("main_ids") or [])
                replay_deck_ids.extend(d.get("extra_ids") or [])
            summary.update({
                "format": parsed["header"]["format"],
                "version_hex": parsed["header"]["version_hex"],
                "compressed": parsed["header"]["compressed"],
                "datasize": parsed["header"]["datasize"],
                "players": players,
                "master_rule": parsed["params"]["master_rule"],
                "response_count": parsed["response_count"],
                "decks": [
                    {
                        "player_name": d["player_name"],
                        "main_count": d["main_count"],
                        "extra_count": d["extra_count"],
                    }
                    for d in parsed["decks"]
                ],
            })
        except Exception as exc:
            summary["parse_error"] = str(exc)

        if self.auto_save_replay:
            try:
                saved_path = save_yrp_bytes(
                    raw_bytes,
                    replay_dir=self.replay_dir,
                    players=players,
                    game_number=gnum,
                    update_last_replay=True,
                )
                summary["saved_path"] = str(saved_path.resolve())
                summary["filename"] = saved_path.name
            except Exception as exc:
                summary["save_error"] = str(exc)

        if self.auto_reconcile:
            try:
                report = self.state.run_reconcile_audit(extra_card_ids=replay_deck_ids)
                if not report["ok"] and summary.get("saved_path"):
                    import json as _json
                    rec_path = Path(summary["saved_path"]).with_suffix(".reconcile.json")
                    rec_path.write_text(_json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                    summary["reconcile_path"] = str(rec_path)
            except Exception:
                pass

        self.state.replays.append(summary)
        self.state.last_replay = summary
        label = summary.get("filename") or f"{len(raw_bytes)}B"
        self.state.add_event("replay_saved", f"Captured duel replay: {label}", summary)

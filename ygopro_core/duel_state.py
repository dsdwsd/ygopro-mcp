from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any, Optional

from .card_db import CardDatabase, CardInfo, is_declarable
from .enums import (
    ATTRIBUTE_NAMES,
    PHASE_NAMES,
    RACE_NAMES,
    CardLocation,
    CardPosition,
    GameMessage,
    PlayerChange,
    PlayerType,
    StocMessage,
    format_attribute,
    format_location,
    format_position,
    format_race,
    format_type,
)
from .protocol import GPS


@dataclass
class DuelCard:
    controller: int = 0  # local: 0=me, 1=opponent
    location: int = 0
    sequence: int = 0
    position: int = 0
    code: int = 0
    info: CardInfo = field(default_factory=CardInfo)
    disabled: bool = False
    semi_nomi_summoned: bool = False
    counters: dict[int, int] = field(default_factory=dict)
    targets: list[tuple[int, int, int]] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)

    def gps_key(self) -> tuple[int, int, int]:
        return (self.controller, self.location, self.sequence)

    def to_dict(self, db: CardDatabase, hide_secret: bool = False, include_desc: bool = False) -> dict[str, Any]:
        loc_name = format_location(self.location, self.sequence)
        pos_name = format_position(self.position)
        # Hide opponent's face-down / hand / deck / facedown extra if code is unknown or hidden
        if hide_secret and self.code == 0:
            return {
                "controller": "me" if self.controller == 0 else "opponent",
                "location": loc_name,
                "sequence": self.sequence,
                "position": pos_name,
                "code": 0,
                "name": "Unknown(Face-down/Hidden)",
            }
        info = self.info if self.info.id else db.get_card(self.code)
        d: dict[str, Any] = {
            "controller": "me" if self.controller == 0 else "opponent",
            "location": loc_name,
            "sequence": self.sequence,
            "position": pos_name,
            "code": self.code,
            "name": info.name if self.code else "Face-down/Unknown",
        }
        if self.code:
            d["type"] = format_type(info.type)
            if info.type & 0x1:
                if info.type & 0x4000000:
                    d["link_rating"] = info.level
                    d["atk"] = info.attack
                else:
                    d["level"] = info.level
                    d["atk"] = info.attack
                    d["def"] = info.defense
                d["attribute"] = format_attribute(info.attribute)
                d["race"] = format_race(info.race)
            if info.type & 0x1000000:
                d["lscale"] = info.lscale
                d["rscale"] = info.rscale
            if include_desc and info.desc:
                d["desc"] = info.desc
        if self.disabled:
            d["disabled"] = True
        if self.counters:
            d["counters"] = {db.get_counter_name(k): v for k, v in self.counters.items() if v > 0}
        if self.hints:
            d["hints"] = list(self.hints)
        return d

    def to_compact_dict(self, db: CardDatabase, hide_secret: bool = False) -> dict[str, Any]:
        """Compact card summary for graveyard/removed/extra zones: drops redundant controller/location/position."""
        if hide_secret and self.code == 0:
            return {"seq": self.sequence, "code": 0, "name": "Unknown(Face-down/Hidden)"}
        info = self.info if self.info.id else db.get_card(self.code)
        d: dict[str, Any] = {
            "seq": self.sequence,
            "code": self.code,
            "name": info.name if self.code else "Face-down/Unknown",
        }
        if self.code:
            d["type"] = format_type(info.type)
            if info.type & 0x1:
                if info.type & 0x4000000:
                    d["link"] = info.level
                    d["atk"] = info.attack
                else:
                    d["lv"] = info.level
                    d["atk"] = info.attack
                    d["def"] = info.defense
                d["attr"] = format_attribute(info.attribute)
                d["race"] = format_race(info.race)
        if self.disabled:
            d["disabled"] = True
        if self.counters:
            d["counters"] = {db.get_counter_name(k): v for k, v in self.counters.items() if v > 0}
        if self.hints:
            d["hints"] = list(self.hints)
        return d


@dataclass
class ChainItem:
    chain_index: int
    controller: int
    location: int
    sequence: int
    code: int
    name: str
    desc: str
    status: str = "active"  # active, solving, solved, negated, disabled
    targets: list[str] = field(default_factory=list)
    target_codes: list[int] = field(default_factory=list)
    cost_banished: list[tuple[str, int]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "chain_index": self.chain_index,
            "controller": "me" if self.controller == 0 else "opponent",
            "location": format_location(self.location, self.sequence),
            "sequence": self.sequence,
            "code": self.code,
            "name": self.name,
            "desc": self.desc,
            "status": self.status,
        }


class DuelState:
    def __init__(self, db: CardDatabase):
        self.db = db
        self.reset_all()

    def reset_all(self) -> None:
        # Room / lobby state
        self.connected = False
        self.stage = "disconnected"  # disconnected, lobby, rps, select_tp, dueling, side_decking, ended
        self.room_mode = 0  # 0=single, 1=match, 2=tag
        self.rule = 0
        self.master_rule = 5
        self.start_lp = 8000
        self.start_hand = 5
        self.draw_count = 1
        self.time_limit = 180
        self.self_slot = 0
        self.is_host = False
        self.players: dict[int, dict[str, Any]] = {}
        self.watch_count = 0
        self.deck_counts: dict[str, int] = {}
        self.last_error: Optional[str] = None
        self.chat_log: list[dict[str, Any]] = []
        self.match_score: dict[str, Any] = {
            "me": 0,
            "opponent": 0,
            "draws": 0,
            "game_number": 0,
            "game_results": [],
        }
        self.opponent_seen_cards: dict[int, CardInfo] = {}
        self.replays: list[dict[str, Any]] = []
        self.last_replay: Optional[dict[str, Any]] = None

        # Duel state
        self.reset_duel()

    def reset_duel(self) -> None:
        self.is_first = True
        self.is_observer = False
        self.lp = {0: self.start_lp, 1: self.start_lp}
        self.time_left = {0: self.time_limit, 1: self.time_limit}
        self.turn = 0
        self.turn_player = 0  # local: 0=me, 1=opponent
        self.phase = 0
        self.deck_reversed = False
        self.cant_check_grave = False
        self.disabled_zone_mask = 0
        self.cards: list[DuelCard] = []
        self.chains: list[ChainItem] = []
        self.player_hints: dict[int, list[str]] = {0: [], 1: []}
        self.global_hints: list[dict[str, Any]] = []
        self.lingering_records: list[dict[str, Any]] = []
        self._recent_field_banishes: list[tuple[int, int, str, int]] = []
        self.fusion_to_grave_this_turn: set[int] = set()
        self.used_this_turn: dict[int, list[str]] = {0: [], 1: []}
        self.turn_counters: dict[str, int] = {
            "me_summons": 0,
            "opp_summons": 0,
            "me_normal_summons": 0,
            "opp_normal_summons": 0,
            "me_monster_effects": 0,
            "opp_monster_effects": 0,
            "me_spells": 0,
            "opp_spells": 0,
        }
        self.reconcile_trace: list[dict[str, Any]] = []
        self._seen_duel_codes: set[int] = set()
        self.last_reconcile_report: Optional[dict[str, Any]] = None
        self.last_hint = ""
        self.select_hint = ""
        self.win_info: Optional[dict[str, Any]] = None
        self.ai_name: Optional[str] = None
        self.pending_prompt: Optional[dict[str, Any]] = None
        self.retry_count = 0

        self._event_seq = 0
        self.events: list[dict[str, Any]] = []

    def add_event(self, kind: str, summary: str, data: Optional[dict[str, Any]] = None) -> None:
        self._event_seq += 1
        entry = {
            "id": self._event_seq,
            "kind": kind,
            "summary": summary,
        }
        if data:
            entry["data"] = data
        self.events.append(entry)
        if len(self.events) > 500:
            self.events = self.events[-500:]

    def local_player(self, p: int) -> int:
        if p in (0, 1):
            return p if self.is_first else (1 - p)
        return p

    def raw_player(self, local_p: int) -> int:
        if local_p in (0, 1):
            return local_p if self.is_first else (1 - local_p)
        return local_p

    # ---------- Card Tracking ----------

    def _create_bundle(self, count: int, controller: int, location: int) -> None:
        for seq in range(max(0, count)):
            self.cards.append(DuelCard(
                controller=controller,
                location=location,
                sequence=seq,
                position=CardPosition.FACEDOWN_ATTACK,
                code=0,
            ))

    def gcs_card_get(self, controller: int, location: int, sequence: int, position: int = 0, create: bool = False) -> Optional[DuelCard]:
        if location == 0:
            return None
        if location & CardLocation.OVERLAY:
            for c in self.cards:
                if c.location == location and c.controller == controller and c.sequence == sequence and c.position == position:
                    return c
        else:
            for c in self.cards:
                if c.location == location and c.controller == controller and c.sequence == sequence:
                    return c
        if create:
            card = DuelCard(controller=controller, location=location, sequence=sequence, position=position or 1)
            self.cards.append(card)
            return card
        return None

    def gcs_overlay_elements(self, parent: DuelCard) -> list[DuelCard]:
        if parent.location & CardLocation.OVERLAY:
            return []
        target_loc = parent.location | CardLocation.OVERLAY
        res = [
            c for c in self.cards
            if (c.location & CardLocation.OVERLAY)
            and c.controller == parent.controller
            and (c.location | CardLocation.OVERLAY) == target_loc
            and c.sequence == parent.sequence
        ]
        res.sort(key=lambda x: x.position)
        return res

    def _record_seen_card(self, controller: int, code: int) -> None:
        if controller == 1 and code > 0 and code not in self.opponent_seen_cards:
            info = self.db.get_card(code)
            if info.id > 0:
                self.opponent_seen_cards[code] = info

    def _set_card_code(self, card: Optional[DuelCard], code: int) -> None:
        if card is None:
            return
        if code > 0 and card.code != code:
            card.code = code
            card.info = self.db.get_card(code)
            self._record_seen_card(card.controller, code)
        elif code == 0:
            card.code = 0
            card.info = CardInfo()

    def _arrange_cards(self) -> None:
        def sort_key(c: DuelCard) -> tuple[int, int, int, int, int, int]:
            # Match Ocgcore.arrangeCards() sort order
            loc_group = 0 if c.location == CardLocation.HAND else 1
            base_loc = -(c.location | CardLocation.OVERLAY)
            is_ov = 0 if (c.location & CardLocation.OVERLAY) else 1
            return (c.controller, loc_group, base_loc, c.sequence, is_ov, c.position)

        self.cards.sort(key=sort_key)
        prev_ctrl = None
        prev_base_loc = None
        prev_seq = None
        seq_counter = 0
        ov_counter = 0
        for c in self.cards:
            if c.location == 0:
                continue
            if prev_ctrl != c.controller or prev_base_loc != (c.location | CardLocation.OVERLAY):
                seq_counter = 0
            if prev_seq != c.sequence:
                ov_counter = 0
            if (c.location & CardLocation.ONFIELD) == 0:
                c.sequence = seq_counter
            if c.location & CardLocation.OVERLAY:
                c.position = ov_counter
                ov_counter += 1
            else:
                seq_counter += 1
            prev_ctrl = c.controller
            prev_base_loc = c.location | CardLocation.OVERLAY
            prev_seq = c.sequence

    def _relocate(self, card_from: DuelCard, to_ctrl: int, to_loc: int, to_seq: int, to_pos: int) -> None:
        bundle = [c for c in self.cards if c.controller == to_ctrl and c.location == to_loc and c is not card_from]
        bundle.sort(key=lambda x: x.sequence)
        idx = max(0, min(len(bundle), to_seq))
        bundle.insert(idx, card_from)
        for i, c in enumerate(bundle):
            c.sequence = i
        card_from.controller = to_ctrl
        card_from.location = to_loc
        card_from.sequence = to_seq
        card_from.position = to_pos

    def gcs_move(self, p1: GPS, p2: GPS, swap: bool = False) -> Optional[DuelCard]:
        c1, l1, s1, pos1 = self.local_player(p1.controller), p1.location, p1.sequence, p1.position
        c2, l2, s2, pos2 = self.local_player(p2.controller), p2.location, p2.sequence, p2.position
        card_from = self.gcs_card_get(c1, l1, s1, pos1, create=True)
        card_to = self.gcs_card_get(c2, l2, s2, pos2, create=False)

        if card_from and not swap and (l1 != l2 or (pos2 & CardPosition.FACEDOWN) > 0):
            card_from.targets.clear()
            card_from.counters.clear()
            card_from.hints.clear()
            card_from.disabled = False
            if l1 != l2 and card_from.code > 0:
                card_from.info = self.db.get_card(card_from.code)

        ov_from = self.gcs_overlay_elements(card_from) if card_from else []
        ov_to = self.gcs_overlay_elements(card_to) if card_to else []

        if swap:
            if card_from:
                card_from.controller, card_from.location, card_from.sequence, card_from.position = c2, l2, s2, pos2
            if card_to:
                card_to.controller, card_to.location, card_to.sequence, card_to.position = c1, l1, s1, pos1
        elif card_to is None or card_to is card_from:
            if card_from:
                card_from.controller, card_from.location, card_from.sequence, card_from.position = c2, l2, s2, pos2
        elif (card_to.location & CardLocation.OVERLAY) == 0:
            if card_to.location & CardLocation.ONFIELD:
                if card_from:
                    card_from.controller, card_from.location, card_from.sequence, card_from.position = c2, l2, s2, pos2
                if card_to:
                    card_to.controller, card_to.location, card_to.sequence, card_to.position = c1, l1, s1, pos1
            else:
                if card_from:
                    self._relocate(card_from, c2, l2, s2, pos2)
        else:
            if card_from:
                card_from.controller, card_from.location, card_from.sequence, card_from.position = c2, l2, s2, pos2 + 500

        if card_from:
            for o in ov_from:
                o.controller = card_from.controller
                o.location = card_from.location | CardLocation.OVERLAY
                o.sequence = card_from.sequence
                o.position += 1000
        if card_to:
            for o in ov_to:
                o.controller = card_to.controller
                o.location = card_to.location | CardLocation.OVERLAY
                o.sequence = card_to.sequence
                o.position += 1000

        # Remove cards moved to location 0
        self.cards = [c for c in self.cards if c.location != 0]
        self._arrange_cards()
        return card_from

    def _apply_query(self, card: Optional[DuelCard], q: dict[str, Any], default_loc: int = 0) -> None:
        if not q:
            return
        if "gps" in q:
            g: GPS = q["gps"]
            lc = self.local_player(g.controller)
            target = self.gcs_card_get(lc, g.location, g.sequence, g.position, create=True)
            if target:
                card = target
                card.controller = lc
                card.location = g.location
                card.sequence = g.sequence
                card.position = g.position
        if card is None:
            return
        if "code" in q:
            self._set_card_code(card, q["code"])
        if card.code > 0 and (card.location & CardLocation.HAND) and card.controller == 1:
            card.position = CardPosition.FACEUP_ATTACK
        if "alias" in q:
            card.info.alias = q["alias"]
        if "type" in q:
            card.info.type = q["type"]
        if "attribute" in q:
            card.info.attribute = q["attribute"]
        if "race" in q:
            card.info.race = q["race"]
        if "attack" in q:
            card.info.attack = q["attack"]
        if "defense" in q:
            card.info.defense = q["defense"]
        if "level" in q or "rank" in q or "link_rating" in q:
            lvl = q.get("level", 0)
            rnk = q.get("rank", 0)
            lnk = q.get("link_rating", 0)
            best = max(lvl, rnk, lnk)
            if best > 0:
                card.info.level = best
        if "lscale" in q:
            card.info.lscale = q["lscale"]
        if "rscale" in q:
            card.info.rscale = q["rscale"]
        if "link_marker" in q:
            card.info.link_marker = q["link_marker"]
        if "disabled" in q:
            card.disabled = q["disabled"]
        if "semi_nomi_summoned" in q:
            card.semi_nomi_summoned = q["semi_nomi_summoned"]
        if "counters" in q:
            card.counters = dict(q["counters"])
        if "overlay_codes" in q:
            ovs = self.gcs_overlay_elements(card)
            codes = q["overlay_codes"]
            for i, code in enumerate(codes):
                if i < len(ovs):
                    self._set_card_code(ovs[i], code)

    # ---------- STOC & GameMessage State Updates ----------

    def handle_stoc(self, parsed: dict[str, Any]) -> None:
        stoc = parsed.get("stoc")
        if stoc == StocMessage.JOIN_GAME:
            self.stage = "lobby"
            self.room_mode = parsed["mode"]
            self.rule = parsed["rule"]
            self.master_rule = parsed["master_rule"]
            self.start_lp = parsed["start_lp"]
            self.start_hand = parsed["start_hand"]
            self.draw_count = parsed["draw_count"]
            self.time_limit = parsed["time_limit"]
            self.players.clear()
            self.add_event("join_game", f"Joined room (mode={self.room_mode}, MR={self.master_rule}, LP={self.start_lp})", parsed)
        elif stoc == StocMessage.TYPE_CHANGE:
            self.self_slot = parsed["slot"]
            self.is_host = parsed["is_host"]
            self.add_event("type_change", f"Self slot={self.self_slot}, is_host={self.is_host}")
        elif stoc == StocMessage.HS_PLAYER_ENTER:
            pos = parsed["pos"]
            self.players[pos] = {"name": parsed["player_name"], "ready": False, "slot": pos}
            self.add_event("player_enter", f"Player '{parsed['player_name']}' entered slot {pos}")
        elif stoc == StocMessage.HS_PLAYER_CHANGE:
            pos = parsed["pos"]
            st = parsed["state"]
            if st == PlayerChange.READY:
                if pos in self.players:
                    self.players[pos]["ready"] = True
                self.add_event("player_ready", f"Slot {pos} is ready")
            elif st == PlayerChange.NOT_READY:
                if pos in self.players:
                    self.players[pos]["ready"] = False
                self.add_event("player_not_ready", f"Slot {pos} not ready")
            elif st in (PlayerChange.LEAVE, PlayerChange.OBSERVE):
                self.players.pop(pos, None)
                self.add_event("player_leave", f"Slot {pos} left/observed")
            elif st < 4:
                p = self.players.pop(pos, None)
                if p:
                    p["slot"] = st
                    self.players[st] = p
        elif stoc == StocMessage.HS_WATCH_CHANGE:
            self.watch_count = parsed["watch_count"]
        elif stoc == StocMessage.ERROR_MSG:
            et = parsed["error_type"]
            sub = parsed["subcode"]
            cid = parsed["card_id"]
            if et == 1:
                msg = f"Join error (code={parsed['code']})"
            elif et == 2:
                card = self.db.get_card(cid) if cid else None
                cname = card.name if card else str(cid)
                msg = f"Deck error subcode={sub} card={cname} ({cid})"
                if self.self_slot in self.players:
                    self.players[self.self_slot]["ready"] = False
            elif et == 3:
                msg = "Side deck error: card counts must match main/extra"
            elif et == 4:
                msg = f"Version error (server expected {parsed['code']})"
            else:
                msg = f"Server error type={et} code={parsed['code']}"
            self.last_error = msg
            self.add_event("error", msg, parsed)
        elif stoc == StocMessage.SELECT_HAND:
            self.stage = "rps"
            self.pending_prompt = {
                "prompt_type": "SelectHand",
                "instructions": "Rock-Paper-Scissors! Call ygo_act with choice=1 (Scissors), 2 (Rock), 3 (Paper), or random=true.",
                "choices": [
                    {"choice": 1, "label": "Scissors"},
                    {"choice": 2, "label": "Rock"},
                    {"choice": 3, "label": "Paper"},
                ],
            }
            self.add_event("select_hand", "Waiting for RPS choice")
        elif stoc == StocMessage.HAND_RESULT:
            names = {1: "Scissors", 2: "Rock", 3: "Paper"}
            s1 = names.get(parsed["self_res"], str(parsed["self_res"]))
            s2 = names.get(parsed["opp_res"], str(parsed["opp_res"]))
            self.add_event("hand_result", f"RPS result: me={s1}, opponent={s2}", parsed)
        elif stoc == StocMessage.SELECT_TP:
            self.stage = "select_tp"
            gnum = self.match_score["game_number"]
            if gnum == 0:
                reason = "You won opening RPS! Choose turn order for Game 1."
            else:
                reason = f"BO3 Side Game: as the loser of Game {gnum}, only you choose turn order for Game {gnum + 1}."
            self.pending_prompt = {
                "prompt_type": "SelectTp",
                "next_game": gnum + 1,
                "match_score": dict(self.match_score),
                "instructions": f"{reason} Call ygo_act with go_first=true (go 1st) or go_first=false (go 2nd).",
                "choices": [
                    {"go_first": True, "label": "Go First"},
                    {"go_first": False, "label": "Go Second"},
                ],
            }
            self.add_event("select_tp", f"Choose turn order for Game {gnum + 1}")
        elif stoc == StocMessage.DUEL_START:
            self.stage = "dueling"
            self.pending_prompt = None
            self.add_event("duel_start", "Duel started")
        elif stoc == StocMessage.DUEL_END:
            self.stage = "ended"
            self.pending_prompt = None
            self.add_event("duel_end", "Duel ended")
        elif stoc == StocMessage.CHANGE_SIDE:
            self.stage = "side_decking"
            self.pending_prompt = {
                "prompt_type": "ChangeSide",
                "match_score": dict(self.match_score),
                "opponent_seen_cards": [c.to_summary(include_desc=True) for c in self.opponent_seen_cards.values()],
                "instructions": (
                    "Side decking between BO3 games! Review match_score, opponent_seen_cards, and current_deck, then call ygo_act with: "
                    "{keep_deck: true}, OR {swaps: [{out_id|out_name, in_id|in_name, count?: 1, out_zone?: 'main'|'extra'}]}, "
                    "OR {swap_out: [id_or_name,...], swap_in: [id_or_name,...]}, OR {deck_dict: {main, extra, side}}."
                ),
            }
            self.add_event("change_side", "Side decking phase")
        elif stoc == StocMessage.WAITING_SIDE:
            self.stage = "side_decking"
            self.pending_prompt = None
            self.add_event("waiting_side", "Waiting for opponent to finish side decking")
        elif stoc == StocMessage.TIME_LIMIT:
            lp = self.local_player(parsed["player"])
            self.time_left[lp] = parsed["left_time"]
        elif stoc == StocMessage.CHAT:
            self.chat_log.append({"player_type": parsed["player_type"], "text": parsed["text"]})
            if len(self.chat_log) > 100:
                self.chat_log = self.chat_log[-100:]
            self.add_event("chat", f"Chat[{parsed['player_type']}]: {parsed['text']}")
        elif stoc == StocMessage.DECK_COUNT:
            self.deck_counts = {k: v for k, v in parsed.items() if k.startswith("p")}

    def handle_game_message(self, gm_id: int, parsed: dict[str, Any]) -> None:
        gm = parsed.get("gm") if parsed.get("gm") is not None else gm_id
        if gm == GameMessage.RETRY:
            self.retry_count += 1
            self.last_error = "Server returned MSG_RETRY: previous response was rejected as invalid."
            self.add_event("retry", self.last_error)
            return

        if gm == GameMessage.WAITING:
            self.pending_prompt = None
            self.add_event("waiting", "Waiting for opponent...")
            return

        if gm == GameMessage.START:
            self.reset_duel()
            self.stage = "dueling"
            self.match_score["game_number"] += 1
            self.is_first = parsed["is_first"]
            self.is_observer = parsed["is_observer"]
            if parsed["master_rule"]:
                self.master_rule = parsed["master_rule"]
            self.lp[self.local_player(0)] = parsed["lp0"]
            self.lp[self.local_player(1)] = parsed["lp1"]
            self._create_bundle(parsed["p0_deck"], self.local_player(0), CardLocation.DECK)
            self._create_bundle(parsed["p0_extra"], self.local_player(0), CardLocation.EXTRA)
            self._create_bundle(parsed["p1_deck"], self.local_player(1), CardLocation.DECK)
            self._create_bundle(parsed["p1_extra"], self.local_player(1), CardLocation.EXTRA)
            self._arrange_cards()
            self.add_event(
                "start",
                f"Duel initialized: going={'1st' if self.is_first else '2nd'}, MR={self.master_rule}, LP={self.lp[0]}/{self.lp[1]}",
            )
            return

        if gm == GameMessage.WIN:
            lp = self.local_player(parsed["player"])
            reason_code = parsed["reason"]
            reason_text = self.db.get_victory_string(reason_code)
            if lp == 2:
                outcome = "draw"
                self.match_score["draws"] += 1
            elif lp == 0:
                outcome = "win"
                self.match_score["me"] += 1
            else:
                outcome = "lose"
                self.match_score["opponent"] += 1
            self.win_info = {"outcome": outcome, "winner_local": lp, "reason_code": reason_code, "reason": reason_text}
            self.match_score["game_results"].append({
                "game": self.match_score["game_number"],
                "outcome": outcome,
                "reason": reason_text,
            })
            self.pending_prompt = None
            self.add_event("win", f"Result: {outcome} ({reason_text})", self.win_info)
            self.run_reconcile_audit()
            return

        if gm == GameMessage.AI_NAME:
            self.ai_name = parsed["ai_name"]
            self.add_event("ai_name", f"Opponent AI: {self.ai_name}")
            return

        if gm == GameMessage.SHOW_HINT:
            txt = parsed["text"]
            self.add_event("show_hint", txt)
            if txt:
                self._record_global_hint(txt)
            return

        if gm == GameMessage.HINT:
            ht = parsed["hint_type"]
            val = parsed["data"]
            if ht == 1:
                self.last_hint = self.db.format_desc(val)
            elif ht == 3:
                self.select_hint = self.db.format_desc(val)
            elif ht in (2, 4, 5):
                txt = self.db.format_desc(val)
                self.add_event("hint", txt)
                if txt:
                    self._record_global_hint(txt)
                    self._attach_hint_to_chain_or_recent(txt)
            elif ht == 6:
                txt = f"Race hint: {format_race(val)}"
                self.add_event("hint", txt)
                self._record_global_hint(txt)
                self._attach_hint_to_chain_or_recent(txt)
            elif ht == 7:
                txt = f"Attribute hint: {format_attribute(val)}"
                self.add_event("hint", txt)
                self._record_global_hint(txt)
                self._attach_hint_to_chain_or_recent(txt)
            elif ht in (8, 10):
                c = self.db.get_card(val)
                txt = f"Card shown: {c.name} ({val})"
                self.add_event("hint", txt)
                if c.name:
                    self._record_global_hint(f"Card effect hint: {c.name} ({val})")
                    self._attach_hint_to_chain_or_recent(f"{c.name} ({val})")
            elif ht == 9:
                txt = f"Number hint: {val}"
                self.add_event("hint", txt)
                self._record_global_hint(txt)
                self._attach_hint_to_chain_or_recent(txt)
            return

        if gm == GameMessage.UPDATE_DATA:
            lp = self.local_player(parsed["player"])
            loc = parsed["location"]
            for idx, entry in enumerate(parsed["entries"]):
                if entry is None:
                    continue
                card = None
                if "gps" not in entry:
                    card = self.gcs_card_get(lp, loc, idx, create=False)
                self._apply_query(card, entry, default_loc=loc)
            return

        if gm == GameMessage.UPDATE_CARD:
            g: GPS = parsed["gps"]
            lp = self.local_player(g.controller)
            card = self.gcs_card_get(lp, g.location, g.sequence, create=False)
            self._apply_query(card, parsed["query"], default_loc=g.location)
            return

        if gm == GameMessage.RELOAD_FIELD:
            self.master_rule = parsed["master_rule"]
            self.cards.clear()
            for raw_p, pdata in enumerate(parsed["players"]):
                lp = self.local_player(raw_p)
                self.lp[lp] = pdata["lp"]
                for m in pdata["mz"]:
                    self.cards.append(DuelCard(controller=lp, location=CardLocation.MONSTER_ZONE, sequence=m["seq"], position=m["pos"]))
                    for z in range(m["xyz_count"]):
                        self.cards.append(DuelCard(controller=lp, location=CardLocation.MONSTER_ZONE | CardLocation.OVERLAY, sequence=m["seq"], position=z))
                for s in pdata["sz"]:
                    self.cards.append(DuelCard(controller=lp, location=CardLocation.SPELL_ZONE, sequence=s["seq"], position=s["pos"]))
                self._create_bundle(pdata["deck_count"], lp, CardLocation.DECK)
                self._create_bundle(pdata["hand_count"], lp, CardLocation.HAND)
                self._create_bundle(pdata["grave_count"], lp, CardLocation.GRAVE)
                self._create_bundle(pdata["removed_count"], lp, CardLocation.REMOVED)
                hidden_ex = max(0, pdata["extra_count"] - pdata["extra_faceup"])
                for i in range(hidden_ex):
                    self.cards.append(DuelCard(controller=lp, location=CardLocation.EXTRA, sequence=i, position=CardPosition.FACEDOWN_ATTACK))
                for i in range(pdata["extra_faceup"]):
                    self.cards.append(DuelCard(controller=lp, location=CardLocation.EXTRA, sequence=hidden_ex + i, position=CardPosition.FACEUP_ATTACK))
            self._arrange_cards()
            self.add_event("reload_field", "Field reloaded")
            return

        if gm == GameMessage.TAG_SWAP:
            lp = self.local_player(parsed["player"])
            self.cards = [
                c for c in self.cards
                if not (c.controller == lp and c.location in (CardLocation.DECK, CardLocation.HAND, CardLocation.EXTRA))
            ]
            for i in range(parsed["deck_count"]):
                c = DuelCard(controller=lp, location=CardLocation.DECK, sequence=i, position=CardPosition.FACEDOWN_ATTACK)
                if i == 0 and parsed["top_deck"]:
                    self._set_card_code(c, parsed["top_deck"])
                self.cards.append(c)
            for i, code in enumerate(parsed["hand_codes"]):
                c = DuelCard(controller=lp, location=CardLocation.HAND, sequence=i, position=CardPosition.FACEDOWN_ATTACK)
                self._set_card_code(c, code)
                self.cards.append(c)
            ex_cnt = len(parsed["extra_codes"])
            fu_cnt = parsed["faceup_extra"]
            for i, code in enumerate(parsed["extra_codes"]):
                pos = CardPosition.FACEUP_ATTACK if i >= (ex_cnt - fu_cnt) else CardPosition.FACEDOWN_ATTACK
                c = DuelCard(controller=lp, location=CardLocation.EXTRA, sequence=i, position=pos)
                self._set_card_code(c, code)
                self.cards.append(c)
            self._arrange_cards()
            self.add_event("tag_swap", f"Tag swap for {'me' if lp == 0 else 'opponent'}")
            return

        if gm == GameMessage.REVERSE_DECK:
            self.deck_reversed = not self.deck_reversed
            return

        if gm == GameMessage.NEW_TURN:
            self.turn += 1
            self.turn_player = self.local_player(parsed["player"])
            who = "me" if self.turn_player == 0 else "opponent"
            self.lingering_records = [r for r in self.lingering_records if r.get("expire_turn", 0) >= self.turn]
            self.global_hints = [h for h in self.global_hints if h.get("turn", 0) >= self.turn - 1]
            self.fusion_to_grave_this_turn.clear()
            self.used_this_turn = {0: [], 1: []}
            for k in self.turn_counters:
                self.turn_counters[k] = 0
            self.add_event("new_turn", f"Turn {self.turn} ({who})")
            return

        if gm == GameMessage.NEW_PHASE:
            self.phase = parsed["phase"]
            self.lingering_records = [
                r for r in self.lingering_records
                if not (r.get("duration") == "until_phase_end" and r.get("active_phase") != self.phase)
            ]
            pname = PHASE_NAMES.get(self.phase, f"Phase({self.phase})")
            self.add_event("new_phase", f"Phase -> {pname}")
            return

        if gm == GameMessage.MOVE:
            code = parsed["code"]
            p1: GPS = parsed["from_gps"]
            p2: GPS = parsed["to_gps"]
            c1, l1, s1 = self.local_player(p1.controller), p1.location, p1.sequence
            card = self.gcs_card_get(c1, l1, s1, p1.position, create=False)
            if card and code:
                self._set_card_code(card, code)
            moved = self.gcs_move(p1, p2)
            if moved and code:
                self._set_card_code(moved, code)
            cname = moved.info.name if (moved and moved.info.name) else (self.db.get_card(code).name if code else "Card")
            who = "me" if self.local_player(p2.controller) == 0 else "opponent"
            # Track recent field -> Removed moves to pair non-targeting temp-banish costs (e.g. 潜海奇袭, 宇宙耀变龙, W：P变幻舞夜)
            if (p1.location & CardLocation.MONSTER_ZONE) and p2.location == CardLocation.REMOVED:
                mcode = moved.code if (moved and moved.code) else code
                if mcode:
                    from_who = "me" if c1 == 0 else "opponent"
                    label = f"{from_who} {cname} (Removed)"
                    if self.chains and self.chains[-1].status == "active" and self.chains[-1].controller == c1:
                        if (label, mcode) not in self.chains[-1].cost_banished:
                            self.chains[-1].cost_banished.append((label, mcode))
                    else:
                        self._recent_field_banishes.append((self._event_seq + 1, c1, label, mcode))
                        if len(self._recent_field_banishes) > 8:
                            self._recent_field_banishes = self._recent_field_banishes[-8:]
            # Clear temporary-banish lingering markers once the banished card(s) return to MonsterZone
            if p1.location == CardLocation.REMOVED and (p2.location & CardLocation.MONSTER_ZONE):
                ret_code = moved.code if (moved and moved.code) else code
                if ret_code:
                    updated_records: list[dict[str, Any]] = []
                    for rec in self.lingering_records:
                        rcodes = rec.get("_returning_codes")
                        if rec.get("is_temp_banish") and isinstance(rcodes, list) and ret_code in rcodes:
                            rcodes.remove(ret_code)
                            if not rcodes and rec.get("duration") == "until_turn_end":
                                continue
                        updated_records.append(rec)
                    self.lingering_records = updated_records
            # Track pending End-Phase grave/banish triggers (e.g. 太古的白石, 烙印融合龙, 异次元侦察机)
            # and track Fusion monsters sent to Grave this turn (e.g. for 赫之圣女 / 白之圣女)
            if p1.location != p2.location:
                mcode = moved.code if (moved and moved.code) else code
                if mcode:
                    if p2.location == CardLocation.GRAVE:
                        minfo = self.db.get_card(mcode)
                        if (minfo.type & 0x41) == 0x41:  # Monster + Fusion
                            self.fusion_to_grave_this_turn.add(self.local_player(p2.controller))
                    if p1.location in (CardLocation.GRAVE, CardLocation.REMOVED):
                        lp_from = "me" if c1 == 0 else "opponent"
                        src_label = "Grave" if p1.location == CardLocation.GRAVE else "Removed"
                        self.lingering_records = [
                            r for r in self.lingering_records
                            if not (
                                r.get("trigger_on_move")
                                and r.get("by") == lp_from
                                and r.get("code") == mcode
                                and r.get("source_loc") == src_label
                            )
                        ]
                    if p2.location in (CardLocation.GRAVE, CardLocation.REMOVED):
                        self._record_delayed_grave_or_banish_trigger(c2=self.local_player(p2.controller), to_loc=p2.location, code=mcode)
                if mcode:
                    self._seen_duel_codes.add(mcode)
                    if p2.location in (CardLocation.GRAVE, CardLocation.REMOVED):
                        self.reconcile_trace.append({
                            "turn": self.turn,
                            "op": "move_gy" if p2.location == CardLocation.GRAVE else "move_removed",
                            "player": self.local_player(p2.controller),
                            "loc": p2.location,
                            "code": mcode,
                        })
            self.add_event("move", f"{cname}: {format_location(p1.location, p1.sequence)} -> {who} {format_location(p2.location, p2.sequence)} ({format_position(p2.position)})")
            return

        if gm == GameMessage.POS_CHANGE:
            code = parsed["code"]
            g = parsed["gps"]
            np = parsed["new_pos"]
            p2 = GPS(controller=g.controller, location=g.location, sequence=g.sequence, position=np)
            card = self.gcs_card_get(self.local_player(g.controller), g.location, g.sequence, create=False)
            if card and code:
                self._set_card_code(card, code)
            moved = self.gcs_move(g, p2)
            if moved and code:
                self._set_card_code(moved, code)
            cname = moved.info.name if (moved and moved.info.name) else (self.db.get_card(code).name if code else "Card")
            self.add_event("pos_change", f"{cname} changed position to {format_position(np)}")
            return

        if gm == GameMessage.SWAP:
            self.gcs_move(parsed["gps1"], parsed["gps2"], swap=True)
            self.add_event("swap", "Cards swapped control/zones")
            return

        if gm == GameMessage.FIELD_DISABLED:
            self.disabled_zone_mask = parsed["zone_mask"]
            return

        if gm in (GameMessage.SUMMONING, GameMessage.SPSUMMONING, GameMessage.FLIPSUMMONING):
            code = parsed["code"]
            g = parsed["gps"]
            lp = self.local_player(g.controller)
            if lp == 0:
                self.turn_counters["me_summons"] += 1
                if gm == GameMessage.SUMMONING:
                    self.turn_counters["me_normal_summons"] += 1
            elif lp == 1:
                self.turn_counters["opp_summons"] += 1
                if gm == GameMessage.SUMMONING:
                    self.turn_counters["opp_normal_summons"] += 1
            cname = self.db.get_card(code).name if code else "Monster"
            who = "me" if lp == 0 else "opponent"
            self.add_event(gm.name.lower(), f"{who} {gm.name}: {cname}")
            return

        if gm == GameMessage.CHAINING:
            code = parsed["code"]
            g = parsed["gps"]
            lp = self.local_player(parsed["chain_player"])
            self._record_seen_card(lp, code)
            cinfo = self.db.get_card(code) if code else CardInfo()
            cname = cinfo.name if code else "Card"
            dtxt = self.db.format_desc(parsed["desc"])
            if lp in (0, 1):
                if code:
                    self._seen_duel_codes.add(code)
                if cname and cname not in self.used_this_turn[lp]:
                    self.used_this_turn[lp].append(cname)
                if code:
                    if cinfo.type & 0x1:
                        self.turn_counters["me_monster_effects" if lp == 0 else "opp_monster_effects"] += 1
                    elif cinfo.type & 0x2:
                        self.turn_counters["me_spells" if lp == 0 else "opp_spells"] += 1
            item = ChainItem(
                chain_index=len(self.chains) + 1,
                controller=lp,
                location=parsed["chain_loc"],
                sequence=parsed["chain_seq"],
                code=code,
                name=cname,
                desc=dtxt,
            )
            # Attach field->Removed moves that just happened right before CHAINING (paying activation cost)
            if self._recent_field_banishes:
                recent = [
                    (lbl, mc)
                    for (ev_seq, ctrl, lbl, mc) in self._recent_field_banishes
                    if ctrl == lp and (self._event_seq - ev_seq) <= 3
                ]
                if recent:
                    item.cost_banished.extend(recent)
                self._recent_field_banishes.clear()
            self.chains.append(item)
            who = "me" if lp == 0 else "opponent"
            self.add_event("chaining", f"Chain Link {item.chain_index}: {who} {cname}" + (f" ({dtxt})" if dtxt else ""))
            return

        if gm == GameMessage.CHAIN_SOLVING:
            idx = parsed["chain_index"] - 1
            if 0 <= idx < len(self.chains):
                self.chains[idx].status = "solving"
            return

        if gm == GameMessage.CHAIN_SOLVED:
            idx = parsed["chain_index"] - 1
            if 0 <= idx < len(self.chains):
                item = self.chains[idx]
                item.status = "solved"
                before_len = len(self.lingering_records)
                before_last = self.lingering_records[-1] if self.lingering_records else None
                self._record_lingering_from_chain(item)
                after_last = self.lingering_records[-1] if self.lingering_records else None
                captured = (len(self.lingering_records) > before_len) or (after_last is not None and after_last is not before_last) or any(
                    r.get("code") == item.code and r.get("turn") == max(1, self.turn) for r in self.lingering_records
                )
                if item.code:
                    self._seen_duel_codes.add(item.code)
                    self.reconcile_trace.append({
                        "turn": max(1, self.turn),
                        "op": "chain_solved",
                        "player": item.controller,
                        "loc": item.location,
                        "code": item.code,
                        "captured": captured,
                    })
            return

        if gm == GameMessage.CHAIN_NEGATED:
            idx = parsed["chain_index"] - 1
            if 0 <= idx < len(self.chains):
                item = self.chains[idx]
                item.status = "negated"
                self._record_lingering_from_chain(item, cost_only=True)
            self.add_event("chain_negated", f"Chain Link {parsed['chain_index']} negated")
            return

        if gm == GameMessage.CHAIN_DISABLED:
            idx = parsed["chain_index"] - 1
            if 0 <= idx < len(self.chains):
                item = self.chains[idx]
                item.status = "disabled"
                self._record_lingering_from_chain(item, cost_only=True)
            self.add_event("chain_disabled", f"Chain Link {parsed['chain_index']} disabled")
            return

        if gm == GameMessage.CHAIN_END:
            self.chains.clear()
            return

        if gm == GameMessage.DRAW:
            lp = self.local_player(parsed["player"])
            codes = parsed["codes"]
            deck_cards = [c for c in self.cards if c.controller == lp and c.location == CardLocation.DECK]
            deck_cards.sort(key=lambda x: x.sequence)
            hand_cnt = sum(1 for c in self.cards if c.controller == lp and c.location == CardLocation.HAND)
            drawn_names = []
            for i, code in enumerate(codes):
                if deck_cards:
                    src = deck_cards[-1]
                    deck_cards.pop()
                    src.location = CardLocation.HAND
                    src.sequence = hand_cnt + i
                    src.position = CardPosition.FACEUP_ATTACK if (lp == 0 or code > 0) else CardPosition.FACEDOWN_ATTACK
                    if code:
                        self._set_card_code(src, code)
                    drawn_names.append(src.info.name if code else "HiddenCard")
            self._arrange_cards()
            who = "me" if lp == 0 else "opponent"
            self.add_event("draw", f"{who} drew {len(codes)}: {', '.join(drawn_names)}")
            return

        if gm == GameMessage.DAMAGE:
            lp = self.local_player(parsed["player"])
            self.lp[lp] -= parsed["amount"]
            who = "me" if lp == 0 else "opponent"
            self.add_event("damage", f"{who} took {parsed['amount']} damage (LP={self.lp[lp]})")
            return

        if gm == GameMessage.PAY_LPCOST:
            lp = self.local_player(parsed["player"])
            self.lp[lp] -= parsed["amount"]
            who = "me" if lp == 0 else "opponent"
            self.add_event("pay_lp", f"{who} paid {parsed['amount']} LP (LP={self.lp[lp]})")
            return

        if gm == GameMessage.RECOVER:
            lp = self.local_player(parsed["player"])
            self.lp[lp] += parsed["amount"]
            who = "me" if lp == 0 else "opponent"
            self.add_event("recover", f"{who} recovered {parsed['amount']} LP (LP={self.lp[lp]})")
            return

        if gm == GameMessage.LPUPDATE:
            lp = self.local_player(parsed["player"])
            self.lp[lp] = parsed["amount"]
            who = "me" if lp == 0 else "opponent"
            self.add_event("lp_update", f"{who} LP set to {self.lp[lp]}")
            return

        if gm in (GameMessage.SHUFFLE_DECK, GameMessage.SHUFFLE_HAND, GameMessage.SHUFFLE_EXTRA):
            lp = self.local_player(parsed["player"])
            loc = {
                GameMessage.SHUFFLE_DECK: CardLocation.DECK,
                GameMessage.SHUFFLE_HAND: CardLocation.HAND,
                GameMessage.SHUFFLE_EXTRA: CardLocation.EXTRA,
            }[gm]
            if lp == 1 or loc == CardLocation.DECK:
                for c in self.cards:
                    if c.controller == lp and c.location == loc and lp == 1 and loc == CardLocation.HAND:
                        self._set_card_code(c, 0)
            self.add_event(gm.name.lower(), f"{'me' if lp == 0 else 'opponent'} shuffled {format_location(loc)}")
            return

        if gm == GameMessage.SWAP_GRAVE_DECK:
            lp = self.local_player(parsed["player"])
            for c in self.cards:
                if c.controller == lp:
                    if c.location == CardLocation.GRAVE:
                        c.location = CardLocation.DECK
                    elif c.location == CardLocation.DECK:
                        c.location = CardLocation.GRAVE
            self._arrange_cards()
            self.add_event("swap_grave_deck", f"{'me' if lp == 0 else 'opponent'} swapped Grave and Deck")
            return

        if gm == GameMessage.SHUFFLE_SET_CARD:
            if parsed["location"] != 0:
                for g1, g2 in zip(parsed["old_gps"], parsed["new_gps"]):
                    c = self.gcs_card_get(self.local_player(g1.controller), g1.location, g1.sequence)
                    if c:
                        self._set_card_code(c, 0)
                        c.controller = self.local_player(g2.controller)
                        c.location = g2.location
                        c.sequence = g2.sequence
            return

        if gm == GameMessage.DECK_TOP:
            lp = self.local_player(parsed["player"])
            deck_cards = [c for c in self.cards if c.controller == lp and c.location == CardLocation.DECK]
            deck_cards.sort(key=lambda x: x.sequence)
            idx = len(deck_cards) - 1 - parsed["offset"]
            if 0 <= idx < len(deck_cards):
                self._set_card_code(deck_cards[idx], parsed["code"])
            return

        if gm in (GameMessage.CONFIRM_DECKTOP, GameMessage.CONFIRM_CARDS, GameMessage.CONFIRM_EXTRATOP):
            names = []
            for item in parsed["cards"]:
                code = item["code"]
                g: GPS = item["gps"]
                lp_g = self.local_player(g.controller)
                self._record_seen_card(lp_g, code)
                c = self.gcs_card_get(lp_g, g.location, g.sequence)
                if c and code:
                    self._set_card_code(c, code)
                names.append(self.db.get_card(code).name if code else "Card")
            self.add_event(gm.name.lower(), f"Confirmed cards: {', '.join(names)}")
            return

        if gm in (GameMessage.ADD_COUNTER, GameMessage.REMOVE_COUNTER):
            g: GPS = parsed["gps"]
            c = self.gcs_card_get(self.local_player(g.controller), g.location, g.sequence)
            ctype = parsed["counter_type"]
            cnt = parsed["count"]
            if c:
                cur = c.counters.get(ctype, 0)
                c.counters[ctype] = (cur + cnt) if gm == GameMessage.ADD_COUNTER else max(0, cur - cnt)
            cname = c.info.name if c and c.info.name else "Card"
            op = "+" if gm == GameMessage.ADD_COUNTER else "-"
            self.add_event(gm.name.lower(), f"{cname}: {op}{cnt} {self.db.get_counter_name(ctype)}")
            return

        if gm == GameMessage.ATTACK:
            att: GPS = parsed["attacker"]
            dfn: GPS = parsed["defender"]
            ac = self.gcs_card_get(self.local_player(att.controller), att.location, att.sequence)
            aname = ac.info.name if ac and ac.info.name else "Monster"
            if dfn.location == 0:
                self.add_event("attack", f"{aname} attacks directly!")
            else:
                dc = self.gcs_card_get(self.local_player(dfn.controller), dfn.location, dfn.sequence)
                dname = dc.info.name if dc and dc.info.name else "Monster"
                self.add_event("attack", f"{aname} attacks {dname}")
            return

        if gm == GameMessage.BATTLE:
            a = parsed["attacker_gps"]
            d = parsed["defender_gps"]
            ac = self.gcs_card_get(self.local_player(a.controller), a.location, a.sequence)
            dc = self.gcs_card_get(self.local_player(d.controller), d.location, d.sequence)
            aname = ac.info.name if ac and ac.info.name else "Attacker"
            dname = dc.info.name if dc and dc.info.name else "Defender"
            self.add_event("battle", f"Battle: {aname} ({parsed['attacker_atk']}/{parsed['attacker_def']}) vs {dname} ({parsed['defender_atk']}/{parsed['defender_def']})")
            return

        if gm in (GameMessage.TOSS_COIN, GameMessage.TOSS_DICE):
            who = "me" if self.local_player(parsed["player"]) == 0 else "opponent"
            self.add_event(gm.name.lower(), f"{who} {gm.name}: {parsed['results']}")
            return

        if gm == GameMessage.BECOME_TARGET:
            names = []
            active_chain = self.chains[-1] if self.chains else None
            for g in parsed["targets"]:
                lp = self.local_player(g.controller)
                c = self.gcs_card_get(lp, g.location, g.sequence)
                cname = c.info.name if c and c.info.name else format_location(g.location, g.sequence)
                names.append(cname)
                if active_chain is not None:
                    who = "me" if lp == 0 else "opponent"
                    label = f"{who} {cname} ({format_location(g.location, g.sequence)})"
                    if label not in active_chain.targets:
                        active_chain.targets.append(label)
                    if c and c.code and c.code not in active_chain.target_codes:
                        active_chain.target_codes.append(c.code)
            self.add_event("become_target", f"Targeted: {', '.join(names)}")
            return

        if gm == GameMessage.EQUIP or gm == GameMessage.CARD_TARGET:
            s: GPS = parsed["source"]
            t: GPS = parsed["target"]
            sc = self.gcs_card_get(self.local_player(s.controller), s.location, s.sequence)
            if sc:
                if gm == GameMessage.EQUIP:
                    sc.targets.clear()
                sc.targets.append((self.local_player(t.controller), t.location, t.sequence))
            return

        if gm == GameMessage.UNEQUIP or gm == GameMessage.CANCEL_TARGET:
            s: GPS = parsed["source"]
            sc = self.gcs_card_get(self.local_player(s.controller), s.location, s.sequence)
            if sc:
                sc.targets.clear()
            return

        if gm == GameMessage.CARD_HINT:
            g: GPS = parsed["gps"]
            c = self.gcs_card_get(self.local_player(g.controller), g.location, g.sequence)
            ht = parsed["hint_type"]
            val = parsed["data"]
            txt = ""
            if ht in (1, 5):
                txt = str(val)
            elif ht == 2:
                txt = self.db.get_card(val).name
            elif ht == 3:
                txt = "/".join(format_race(val))
            elif ht == 4:
                txt = "/".join(format_attribute(val))
            elif ht == 6:
                txt = self.db.format_desc(val)
            if c and txt:
                if txt not in c.hints:
                    c.hints.append(txt)
            elif c and ht == 7:
                rem = self.db.format_desc(val)
                c.hints = [h for h in c.hints if h != rem]
            return

        if gm == GameMessage.PLAYER_HINT:
            lp = self.local_player(parsed["player"])
            ht = parsed["hint_type"]
            val = parsed["data"]
            if val == 38723936 and lp == 0:
                self.cant_check_grave = (ht == 6)
            if lp in (0, 1):
                if ht == 7:
                    rem = self.db.format_desc(val)
                    self.player_hints[lp] = [h for h in self.player_hints[lp] if h != rem]
                else:
                    txt = ""
                    if ht in (1, 5):
                        txt = str(val)
                    elif ht == 2:
                        txt = self.db.get_card(val).name
                    elif ht == 3:
                        txt = "/".join(format_race(val))
                    elif ht == 4:
                        txt = "/".join(format_attribute(val))
                    elif ht == 6:
                        txt = self.db.format_desc(val)
                    if txt and txt not in self.player_hints[lp]:
                        self.player_hints[lp].append(txt)
            return

        if gm == GameMessage.MISSED_EFFECT:
            c = self.db.get_card(parsed["code"])
            self.add_event("missed_effect", f"Missed timing: {c.name}")
            return

        # Interactive Prompts
        self._build_prompt(gm, parsed)

    # ---------- Interactive Prompt Builder ----------

    def _enrich_gps_card(self, code: int, g: GPS) -> dict[str, Any]:
        lp = self.local_player(g.controller)
        card = self.gcs_card_get(lp, g.location, g.sequence, g.position, create=False)
        eff_code = code if code > 0 else (card.code if card else 0)
        info = self.db.get_card(eff_code) if eff_code > 0 else CardInfo()
        out = {
            "code": eff_code,
            "name": info.name if eff_code else "Unknown",
            "controller": "me" if lp == 0 else "opponent",
            "location": format_location(g.location, g.sequence),
            "sequence": g.sequence,
            "position": format_position(card.position if card else g.position),
        }
        if eff_code:
            out["type"] = format_type(info.type)
            if info.type & 0x1:
                out["atk"] = info.attack
                out["def"] = info.defense
                out["level"] = info.level
            out["desc"] = info.desc
        return out

    def _build_prompt(self, gm: GameMessage, parsed: dict[str, Any]) -> None:
        hint_prefix = self.select_hint or self.last_hint
        self.select_hint = ""

        if gm == GameMessage.SELECT_IDLECMD:
            def _fmt_list(lst: list[dict[str, Any]]) -> list[dict[str, Any]]:
                res = []
                for item in lst:
                    d = self._enrich_gps_card(item["code"], item["gps"])
                    d["index"] = item["index"]
                    res.append(d)
                return res

            acts = []
            for item in parsed["activatables"]:
                d = self._enrich_gps_card(item["code"], item["gps"])
                d["index"] = item["index"]
                d["effect_desc"] = self.db.format_desc(item["desc"])
                acts.append(d)

            self.pending_prompt = {
                "prompt_type": "SelectIdleCmd",
                "instructions": (
                    "Main Phase idle actions. Call ygo_act with action in "
                    "['summon','spsummon','pos_change','mset','sset','activate','battle_phase','end_phase','shuffle'] "
                    "and index (0-based in that list, omitted for battle_phase/end_phase/shuffle)."
                ),
                "summons": _fmt_list(parsed["summons"]),
                "spsummons": _fmt_list(parsed["spsummons"]),
                "pos_changes": _fmt_list(parsed["pos_changes"]),
                "msets": _fmt_list(parsed["msets"]),
                "ssets": _fmt_list(parsed["ssets"]),
                "activatables": acts,
                "can_battle_phase": parsed["can_bp"],
                "can_end_phase": parsed["can_ep"],
                "can_shuffle": parsed["can_shuffle"],
            }

        elif gm == GameMessage.SELECT_BATTLECMD:
            acts = []
            for item in parsed["activatables"]:
                d = self._enrich_gps_card(item["code"], item["gps"])
                d["index"] = item["index"]
                d["effect_desc"] = self.db.format_desc(item["desc"])
                acts.append(d)
            atks = []
            for item in parsed["attackers"]:
                d = self._enrich_gps_card(item["code"], item["gps"])
                d["index"] = item["index"]
                d["can_direct"] = item["can_direct"]
                atks.append(d)
            self.pending_prompt = {
                "prompt_type": "SelectBattleCmd",
                "instructions": (
                    "Battle Phase actions. Call ygo_act with action in "
                    "['activate','attack','main2','end_phase'] and index (0-based in that list)."
                ),
                "activatables": acts,
                "attackers": atks,
                "can_main2": parsed["can_mp2"],
                "can_end_phase": parsed["can_ep"],
            }

        elif gm == GameMessage.SELECT_EFFECTYN:
            d = self._enrich_gps_card(parsed["code"], parsed["gps"])
            dtxt = self.db.format_desc(parsed["desc"])
            self.pending_prompt = {
                "prompt_type": "SelectEffectYn",
                "hint": hint_prefix,
                "effect_desc": dtxt,
                "card": d,
                "instructions": f"Activate effect of {d['name']}? Call ygo_act with yes=true or yes=false.",
            }

        elif gm == GameMessage.SELECT_YESNO:
            qtxt = self.db.format_desc(parsed["desc"])
            self.pending_prompt = {
                "prompt_type": "SelectYesNo",
                "question": qtxt,
                "hint": hint_prefix,
                "instructions": f"Question: '{qtxt}'. Call ygo_act with yes=true or yes=false.",
            }

        elif gm == GameMessage.SELECT_OPTION:
            opts = [{"index": i, "text": self.db.format_desc(d)} for i, d in enumerate(parsed["descs"])]
            self.pending_prompt = {
                "prompt_type": "SelectOption",
                "hint": hint_prefix,
                "options": opts,
                "instructions": "Choose one option by index: call ygo_act with index=<int>.",
            }

        elif gm == GameMessage.SELECT_CARD:
            cards = []
            for item in parsed["cards"]:
                d = self._enrich_gps_card(item["code"], item["gps"])
                d["index"] = item["index"]
                cards.append(d)
            self.pending_prompt = {
                "prompt_type": "SelectCard",
                "hint": hint_prefix,
                "cancelable": parsed["cancelable"],
                "min": parsed["min"],
                "max": parsed["max"],
                "cards": cards,
                "instructions": (
                    f"Select {parsed['min']}..{parsed['max']} card indices (0-based). "
                    "Call ygo_act with indices=[...]"
                    + (" or cancel=true." if parsed["cancelable"] else ".")
                ),
            }

        elif gm == GameMessage.SELECT_UNSELECT:
            sel = []
            for item in parsed["selectable"]:
                d = self._enrich_gps_card(item["code"], item["gps"])
                d["index"] = item["index"]
                sel.append(d)
            unsel = []
            for item in parsed["unselectable"]:
                d = self._enrich_gps_card(item["code"], item["gps"])
                d["index"] = item["index"]
                unsel.append(d)
            parts = ["Incremental selection: call ygo_act with index=<int> (from selectable to add, or currently_selected to remove)."]
            if parsed["finishable"]:
                parts.append("Requirement met: call finish=true to CONFIRM and complete selection.")
            elif parsed["cancelable"]:
                parts.append("Not enough selected yet: call cancel=true to ABORT this action.")
            self.pending_prompt = {
                "prompt_type": "SelectUnselect",
                "hint": hint_prefix,
                "finishable": parsed["finishable"],
                "cancelable": parsed["cancelable"],
                "min": parsed["min"],
                "max": parsed["max"],
                "selectable": sel,
                "currently_selected": unsel,
                "instructions": " ".join(parts),
            }

        elif gm == GameMessage.SELECT_CHAIN:
            chains = []
            has_forced = False
            for ch in parsed["chains"]:
                d = self._enrich_gps_card(ch["code"], ch["gps"])
                d["index"] = ch["index"]
                d["forced"] = ch["forced"]
                d["flag"] = ch["flag"]
                d["effect_desc"] = self.db.format_desc(ch["desc"])
                if ch["forced"]:
                    has_forced = True
                chains.append(d)
            self.pending_prompt = {
                "prompt_type": "SelectChain",
                "hint": hint_prefix,
                "has_forced": has_forced,
                "can_pass": not has_forced,
                "chains": chains,
                "instructions": (
                    "Chain window. Call ygo_act with index=<int> to activate a chain option"
                    + (" (FORCED: passing is illegal!)." if has_forced else ", or pass_chain=true (or index=-1) to pass.")
                ),
            }

        elif gm in (GameMessage.SELECT_PLACE, GameMessage.SELECT_DISFIELD):
            raw_p = parsed["player"]
            mask = parsed["field_mask"]
            zones = self._decode_field_mask(raw_p, mask)
            pname = "SelectPlace" if gm == GameMessage.SELECT_PLACE else "SelectDisfield"
            imperm_cols: list[str] = []
            me_sz_by_seq = {
                c.sequence: c
                for c in self.cards
                if c.controller == 0 and c.location == 8 and 0 <= c.sequence < 5
            }
            for z in zones:
                if z["owner"] == "me" and z["location"] == 4 and 0 <= z["sequence"] < 5:
                    sz_c = me_sz_by_seq.get(z["sequence"])
                    if sz_c is not None:
                        cname = self.db.get_card(sz_c.code).name if sz_c.code else "SetCard"
                        z["same_column_spell"] = cname
                        if sz_c.code == 10045474:
                            imperm_cols.append(z["label"])
            instr = (
                f"Select {parsed['count']} zone(s) from valid_zones by zone_index: "
                "call ygo_act with zone_indices=[...]"
                + (" or cancel=true." if parsed["cancelable"] else ".")
            )
            if imperm_cols:
                instr += f" [Warning: Infinite Impermanence is in same column as {imperm_cols}; avoid placing Trap Monsters there.]"
            self.pending_prompt = {
                "prompt_type": pname,
                "hint": hint_prefix,
                "raw_player": raw_p,
                "count": parsed["count"],
                "cancelable": parsed["cancelable"],
                "valid_zones": zones,
                "instructions": instr,
            }

        elif gm == GameMessage.SELECT_POSITION:
            pos_bits = parsed["positions"]
            opts = []
            for bit in (1, 2, 4, 8):
                if pos_bits & bit:
                    opts.append({"position": bit, "label": format_position(bit)})
            c = self.db.get_card(parsed["code"])
            self.pending_prompt = {
                "prompt_type": "SelectPosition",
                "card": c.to_summary(),
                "options": opts,
                "instructions": "Choose battle position: call ygo_act with position=<1|2|4|8> (or label).",
            }

        elif gm == GameMessage.SELECT_TRIBUTE:
            cards = []
            for item in parsed["cards"]:
                d = self._enrich_gps_card(item["code"], item["gps"])
                d["index"] = item["index"]
                d["tribute_value"] = item["tribute_value"]
                cards.append(d)
            valid_combos = self._solve_tribute_combos(cards, parsed["min"], parsed["max"], limit=20)
            self.pending_prompt = {
                "prompt_type": "SelectTribute",
                "hint": hint_prefix,
                "cancelable": parsed["cancelable"],
                "min": parsed["min"],
                "max": parsed["max"],
                "cards": cards,
                "sample_valid_combinations": valid_combos,
                "instructions": (
                    f"Select tributes whose tribute_value sum >= {parsed['min']} (count <= {parsed['max']}). "
                    "Call ygo_act with indices=[...]"
                    + (" or cancel=true." if parsed["cancelable"] else ".")
                ),
            }

        elif gm in (GameMessage.SORT_CARD, GameMessage.SORT_CHAIN):
            cards = []
            for item in parsed["cards"]:
                d = self._enrich_gps_card(item["code"], item["gps"])
                d["index"] = item["index"]
                cards.append(d)
            pname = "SortCard" if gm == GameMessage.SORT_CARD else "SortChain"
            self.pending_prompt = {
                "prompt_type": pname,
                "cards": cards,
                "instructions": (
                    f"Specify order for all {len(cards)} items: call ygo_act with order=[...] "
                    "(a permutation of 0..N-1 specifying the order rank for each item index, or [0,1,...] for default order)."
                ),
            }

        elif gm == GameMessage.SELECT_COUNTER:
            cards = []
            for item in parsed["cards"]:
                d = self._enrich_gps_card(item["code"], item["gps"])
                d["index"] = item["index"]
                d["available"] = item["available"]
                cards.append(d)
            cname = self.db.get_counter_name(parsed["counter_type"])
            self.pending_prompt = {
                "prompt_type": "SelectCounter",
                "counter_name": cname,
                "required_total": parsed["required"],
                "cards": cards,
                "instructions": (
                    f"Remove {parsed['required']} '{cname}' counter(s) total across cards. "
                    "Call ygo_act with counts=[c0, c1, ...] matching len(cards) with sum==required_total."
                ),
            }

        elif gm == GameMessage.SELECT_SUM:
            must_cards = []
            for item in parsed["must_cards"]:
                d = self._enrich_gps_card(item["code"], item["gps"])
                d["index"] = item["index"]
                d["val1"] = item["val1"]
                d["val2"] = item["val2"]
                must_cards.append(d)
            can_cards = []
            for item in parsed["can_cards"]:
                d = self._enrich_gps_card(item["code"], item["gps"])
                d["index"] = item["index"]
                d["val1"] = item["val1"]
                d["val2"] = item["val2"]
                can_cards.append(d)
            valid_combos = self._solve_sum_combos(
                must_cards, can_cards, parsed["target_sum"], parsed["min"], parsed["max"], parsed["overflow"], limit=20
            )
            self.pending_prompt = {
                "prompt_type": "SelectSum",
                "hint": hint_prefix,
                "overflow": parsed["overflow"],
                "target_sum": parsed["target_sum"],
                "min": parsed["min"],
                "max": parsed["max"],
                "must_cards": must_cards,
                "can_cards": can_cards,
                "sample_valid_combinations": valid_combos,
                "instructions": (
                    f"Select indices from can_cards (min={parsed['min']}, max={parsed['max']}) "
                    f"so total sum with must_cards {'is >= (minimal)' if parsed['overflow'] else 'equals'} {parsed['target_sum']}. "
                    "Call ygo_act with indices=[...] (indices into can_cards; pick from sample_valid_combinations!)."
                ),
            }

        elif gm == GameMessage.ROCK_PAPER_SCISSORS:
            self.pending_prompt = {
                "prompt_type": "RockPaperScissors",
                "instructions": "In-duel RPS! Call ygo_act with choice=1 (Scissors), 2 (Rock), or 3 (Paper).",
            }

        elif gm == GameMessage.ANNOUNCE_RACE:
            avail = [
                {"bit": 1 << i, "name": RACE_NAMES[1 << i]}
                for i in range(26)
                if (parsed["available_mask"] & (1 << i)) and (1 << i) in RACE_NAMES
            ]
            self.pending_prompt = {
                "prompt_type": "AnnounceRace",
                "count": parsed["count"],
                "available_races": avail,
                "instructions": f"Declare {parsed['count']} Monster Type(s): call ygo_act with races=[...] (names or bitmasks).",
            }

        elif gm == GameMessage.ANNOUNCE_ATTRIB:
            avail = [
                {"bit": 1 << i, "name": ATTRIBUTE_NAMES[1 << i]}
                for i in range(7)
                if (parsed["available_mask"] & (1 << i)) and (1 << i) in ATTRIBUTE_NAMES
            ]
            self.pending_prompt = {
                "prompt_type": "AnnounceAttrib",
                "count": parsed["count"],
                "available_attributes": avail,
                "instructions": f"Declare {parsed['count']} Attribute(s): call ygo_act with attributes=[...] (names or bitmasks).",
            }

        elif gm == GameMessage.ANNOUNCE_CARD:
            opcodes = parsed["opcodes"]
            samples = [c.to_summary() for c in self.db.filter_declarable(opcodes, limit=25)]
            self.pending_prompt = {
                "prompt_type": "AnnounceCard",
                "opcodes": opcodes,
                "sample_valid_cards": samples,
                "instructions": "Declare a card ID matching opcodes: call ygo_act with card_id=<int> (use ygo_search_cards if needed).",
            }

        elif gm == GameMessage.ANNOUNCE_NUMBER:
            opts = [{"index": i, "number": num} for i, num in enumerate(parsed["numbers"])]
            self.pending_prompt = {
                "prompt_type": "AnnounceNumber",
                "options": opts,
                "instructions": "Declare a number by index (or number): call ygo_act with index=<int>.",
            }

        if self.pending_prompt:
            if not (gm == GameMessage.SELECT_CHAIN and len(self.pending_prompt.get("chains", [])) == 0):
                self.add_event("prompt", f"Prompt: {self.pending_prompt['prompt_type']}", {"prompt_type": self.pending_prompt["prompt_type"]})

    # ---------- Zone / Combinatorial Solvers ----------

    def _decode_field_mask(self, raw_player: int, mask: int) -> list[dict[str, Any]]:
        zones: list[dict[str, Any]] = []
        idx = 0
        for half_idx in range(2):
            ctrl_raw = raw_player if half_idx == 0 else (1 - raw_player)
            owner = "me" if self.local_player(ctrl_raw) == 0 else "opponent"
            half = (mask & 0xFFFF) if half_idx == 0 else ((mask >> 16) & 0xFFFF)
            # Monster zones 0..6
            mz = half & 0x7F
            for seq in range(7):
                if mz & (1 << seq):
                    label = f"{owner} {'EMZ' if seq >= 5 else 'MZ'}{seq}"
                    zones.append({
                        "zone_index": idx,
                        "raw_controller": ctrl_raw,
                        "owner": owner,
                        "location": CardLocation.MONSTER_ZONE,
                        "location_name": format_location(CardLocation.MONSTER_ZONE, seq),
                        "sequence": seq,
                        "label": label,
                    })
                    idx += 1
            # Spell/Trap zones 0..4
            sz = (half >> 8) & 0x1F
            for seq in range(5):
                if sz & (1 << seq):
                    zones.append({
                        "zone_index": idx,
                        "raw_controller": ctrl_raw,
                        "owner": owner,
                        "location": CardLocation.SPELL_ZONE,
                        "location_name": "SpellZone",
                        "sequence": seq,
                        "label": f"{owner} ST{seq}",
                    })
                    idx += 1
            # Field zone seq 5
            if half & 0x2000:
                zones.append({
                    "zone_index": idx,
                    "raw_controller": ctrl_raw,
                    "owner": owner,
                    "location": CardLocation.SPELL_ZONE,
                    "location_name": "FieldZone",
                    "sequence": 5,
                    "label": f"{owner} FieldZone",
                })
                idx += 1
            # Pendulum zones seq 6, 7
            if half & 0x8000:
                zones.append({
                    "zone_index": idx,
                    "raw_controller": ctrl_raw,
                    "owner": owner,
                    "location": CardLocation.SPELL_ZONE,
                    "location_name": "PendulumZone",
                    "sequence": 7,
                    "label": f"{owner} PendulumRight(seq7)",
                })
                idx += 1
            if half & 0x4000:
                zones.append({
                    "zone_index": idx,
                    "raw_controller": ctrl_raw,
                    "owner": owner,
                    "location": CardLocation.SPELL_ZONE,
                    "location_name": "PendulumZone",
                    "sequence": 6,
                    "label": f"{owner} PendulumLeft(seq6)",
                })
                idx += 1
        return zones

    def _solve_tribute_combos(
        self, cards: list[dict[str, Any]], min_val: int, max_cnt: int, limit: int = 20
    ) -> list[list[int]]:
        n = len(cards)
        combos: list[list[int]] = []
        for k in range(1, min(n, max_cnt) + 1):
            for idxs in combinations(range(n), k):
                total = sum(cards[i]["tribute_value"] for i in idxs)
                if total >= min_val or k == max_cnt:
                    if total >= min_val:
                        combos.append(list(idxs))
                        if len(combos) >= limit:
                            return combos
        return combos

    def _is_valid_sum_selection(
        self,
        must_cards: list[dict[str, Any]],
        can_cards: list[dict[str, Any]],
        selected_indices: list[int],
        target_sum: int,
        min_sel: int,
        max_sel: int,
        overflow: bool,
    ) -> bool:
        if len(selected_indices) < min_sel or len(selected_indices) > max_sel:
            return False
        if len(set(selected_indices)) != len(selected_indices):
            return False
        chosen = must_cards + [can_cards[i] for i in selected_indices]

        def _achievable_sums(items: list[dict[str, Any]]) -> set[int]:
            sums = {0}
            for it in items:
                v1, v2 = it["val1"], it["val2"]
                nxt = set()
                for s in sums:
                    nxt.add(s + v1)
                    if v2 != v1:
                        nxt.add(s + v2)
                sums = nxt
            return sums

        if not overflow:
            return target_sum in _achievable_sums(chosen)

        # Overflow mode: sum >= target_sum AND no strict non-empty subset (including must+can subsets) has sum >= target_sum
        # Match Ocgcore.queryCorrectOverSumList: exactly 1 subset of chosen (Wait: Ocgcore checks all subsets of chosen and requires count == 1!)
        # Wait: if chosen itself >= target_sum and no proper subset >= target_sum, then count == 1!
        if not any(s >= target_sum for s in _achievable_sums(chosen)):
            return False
        for r in range(1, len(chosen)):
            for sub in combinations(chosen, r):
                if any(s >= target_sum for s in _achievable_sums(list(sub))):
                    return False
        return True

    def _solve_sum_combos(
        self,
        must_cards: list[dict[str, Any]],
        can_cards: list[dict[str, Any]],
        target_sum: int,
        min_sel: int,
        max_sel: int,
        overflow: bool,
        limit: int = 20,
    ) -> list[list[int]]:
        n = len(can_cards)
        combos: list[list[int]] = []
        hi = min(n, max_sel)
        lo = max(0, min_sel)
        if n <= 16:
            for k in range(lo, hi + 1):
                for idxs in combinations(range(n), k):
                    idx_list = list(idxs)
                    if self._is_valid_sum_selection(must_cards, can_cards, idx_list, target_sum, min_sel, max_sel, overflow):
                        combos.append(idx_list)
                        if len(combos) >= limit:
                            return combos
        else:
            # Backtracking for large lists
            def bt(start: int, cur: list[int]) -> None:
                if len(combos) >= limit:
                    return
                if lo <= len(cur) <= hi:
                    if self._is_valid_sum_selection(must_cards, can_cards, cur, target_sum, min_sel, max_sel, overflow):
                        combos.append(list(cur))
                        if len(combos) >= limit:
                            return
                if len(cur) >= hi:
                    return
                for i in range(start, n):
                    cur.append(i)
                    bt(i + 1, cur)
                    cur.pop()

            bt(0, [])
        return combos

    # ---------- Response Validation & Encoding ----------

    def build_and_validate_response(self, action: dict[str, Any]) -> tuple[str, bytes]:
        import struct

        p = self.pending_prompt
        if not p:
            raise ValueError("No pending prompt to respond to right now.")
        ptype = p["prompt_type"]

        if ptype == "SelectHand":
            if action.get("random"):
                import random
                ch = random.choice([1, 2, 3])
            else:
                ch = action.get("choice")
            if ch not in (1, 2, 3):
                raise ValueError("SelectHand requires choice=1 (Scissors), 2 (Rock), 3 (Paper), or random=true.")
            return "hand", bytes([ch])

        if ptype == "SelectTp":
            if "go_first" not in action:
                raise ValueError("SelectTp requires go_first=true or go_first=false.")
            return "tp", bytes([1 if action["go_first"] else 0])

        if ptype == "SelectIdleCmd":
            act = str(action.get("action", "")).lower()
            idx = action.get("index", 0)
            cmd_map = {
                "summon": (0, "summons"),
                "spsummon": (1, "spsummons"),
                "pos_change": (2, "pos_changes"),
                "mset": (3, "msets"),
                "sset": (4, "ssets"),
                "activate": (5, "activatables"),
            }
            if act in cmd_map:
                cmd_code, key = cmd_map[act]
                lst = p[key]
                if not isinstance(idx, int) or idx < 0 or idx >= len(lst):
                    raise ValueError(f"Invalid index {idx} for {act} (available: 0..{len(lst) - 1}).")
                return "response", struct.pack("<i", (idx << 16) + cmd_code)
            if act in ("battle_phase", "bp"):
                if not p["can_battle_phase"]:
                    raise ValueError("Cannot enter Battle Phase right now.")
                return "response", struct.pack("<i", 6)
            if act in ("end_phase", "ep"):
                if not p["can_end_phase"]:
                    raise ValueError("Cannot enter End Phase right now.")
                return "response", struct.pack("<i", 7)
            if act == "shuffle":
                if not p["can_shuffle"]:
                    raise ValueError("Shuffle hand is not available.")
                return "response", struct.pack("<i", 8)
            raise ValueError(f"Unknown SelectIdleCmd action '{act}'.")

        if ptype == "SelectBattleCmd":
            act = str(action.get("action", "")).lower()
            idx = action.get("index", 0)
            if act == "activate":
                lst = p["activatables"]
                if not isinstance(idx, int) or idx < 0 or idx >= len(lst):
                    raise ValueError(f"Invalid index {idx} for activate (available: 0..{len(lst) - 1}).")
                return "response", struct.pack("<i", (idx << 16) + 0)
            if act == "attack":
                lst = p["attackers"]
                if not isinstance(idx, int) or idx < 0 or idx >= len(lst):
                    raise ValueError(f"Invalid index {idx} for attack (available: 0..{len(lst) - 1}).")
                return "response", struct.pack("<i", (idx << 16) + 1)
            if act in ("main2", "mp2"):
                if not p["can_main2"]:
                    raise ValueError("Cannot enter Main Phase 2 right now.")
                return "response", struct.pack("<i", 2)
            if act in ("end_phase", "ep"):
                if not p["can_end_phase"]:
                    raise ValueError("Cannot enter End Phase right now.")
                return "response", struct.pack("<i", 3)
            raise ValueError(f"Unknown SelectBattleCmd action '{act}'.")

        if ptype in ("SelectEffectYn", "SelectYesNo"):
            if "yes" not in action:
                raise ValueError(f"{ptype} requires yes=true or yes=false.")
            return "response", struct.pack("<i", 1 if action["yes"] else 0)

        if ptype == "SelectOption":
            idx = action.get("index")
            opts = p["options"]
            if not isinstance(idx, int) or idx < 0 or idx >= len(opts):
                raise ValueError(f"SelectOption requires index in 0..{len(opts) - 1}.")
            return "response", struct.pack("<i", idx)

        if ptype == "SelectChain":
            if action.get("pass_chain") or action.get("index") == -1:
                if p["has_forced"]:
                    raise ValueError("Cannot pass SelectChain: there is a FORCED effect that must be activated.")
                return "response", struct.pack("<i", -1)
            idx = action.get("index")
            chains = p["chains"]
            if not isinstance(idx, int) or idx < 0 or idx >= len(chains):
                raise ValueError(f"SelectChain requires index in 0..{len(chains) - 1} or pass_chain=true.")
            return "response", struct.pack("<i", idx)

        if ptype == "SelectCard":
            if action.get("cancel"):
                if not p["cancelable"]:
                    raise ValueError("SelectCard is not cancelable.")
                return "response", struct.pack("<i", -1)
            idxs = action.get("indices")
            if not isinstance(idxs, list):
                raise ValueError("SelectCard requires indices=[...] (or cancel=true).")
            n = len(p["cards"])
            if len(set(idxs)) != len(idxs):
                raise ValueError("SelectCard indices must be distinct.")
            if any(not isinstance(i, int) or i < 0 or i >= n for i in idxs):
                raise ValueError(f"SelectCard indices out of range 0..{n - 1}.")
            if not (p["min"] <= len(idxs) <= p["max"]):
                raise ValueError(f"SelectCard requires {p['min']}..{p['max']} cards, got {len(idxs)}.")
            return "response", bytes([len(idxs)] + idxs)

        if ptype == "SelectUnselect":
            if action.get("finish") or action.get("cancel"):
                if not (p["finishable"] or p["cancelable"]):
                    raise ValueError("SelectUnselect is neither finishable nor cancelable yet.")
                return "response", struct.pack("<i", -1)
            idx = action.get("index")
            total = len(p["selectable"]) + len(p["currently_selected"])
            if not isinstance(idx, int) or idx < 0 or idx >= total:
                raise ValueError(f"SelectUnselect requires index in 0..{total - 1} or finish=true.")
            return "response", bytes([1, idx])

        if ptype == "SelectTribute":
            if action.get("cancel"):
                if not p["cancelable"]:
                    raise ValueError("SelectTribute is not cancelable.")
                return "response", struct.pack("<i", -1)
            idxs = action.get("indices")
            if not isinstance(idxs, list):
                raise ValueError("SelectTribute requires indices=[...].")
            cards = p["cards"]
            if len(set(idxs)) != len(idxs):
                raise ValueError("SelectTribute indices must be distinct.")
            if any(not isinstance(i, int) or i < 0 or i >= len(cards) for i in idxs):
                raise ValueError(f"SelectTribute indices out of range 0..{len(cards) - 1}.")
            if len(idxs) > p["max"]:
                raise ValueError(f"SelectTribute max cards is {p['max']}, got {len(idxs)}.")
            total_val = sum(cards[i]["tribute_value"] for i in idxs)
            if total_val < p["min"]:
                raise ValueError(f"SelectTribute sum of tribute_value ({total_val}) < required {p['min']}.")
            return "response", bytes([len(idxs)] + idxs)

        if ptype == "SelectSum":
            idxs = action.get("indices")
            if not isinstance(idxs, list):
                raise ValueError("SelectSum requires indices=[...] (into can_cards).")
            can_cards = p["can_cards"]
            must_cards = p["must_cards"]
            if any(not isinstance(i, int) or i < 0 or i >= len(can_cards) for i in idxs):
                raise ValueError(f"SelectSum indices out of range 0..{len(can_cards) - 1}.")
            if not self._is_valid_sum_selection(
                must_cards, can_cards, idxs, p["target_sum"], p["min"], p["max"], p["overflow"]
            ):
                raise ValueError(
                    f"Invalid SelectSum combination {idxs}. Try one of sample_valid_combinations: {p['sample_valid_combinations'][:5]}"
                )
            must_cnt = len(must_cards)
            payload = [must_cnt + len(idxs)] + list(range(must_cnt)) + idxs
            return "response", bytes(payload)

        if ptype in ("SelectPlace", "SelectDisfield"):
            if action.get("cancel"):
                if not p["cancelable"]:
                    raise ValueError(f"{ptype} is not cancelable.")
                return "response", bytes([p["raw_player"], 0, 0])
            zidxs = action.get("zone_indices")
            if not isinstance(zidxs, list):
                raise ValueError(f"{ptype} requires zone_indices=[...].")
            zones = p["valid_zones"]
            if len(set(zidxs)) != len(zidxs):
                raise ValueError("zone_indices must be distinct.")
            if len(zidxs) != p["count"]:
                raise ValueError(f"{ptype} requires exactly {p['count']} zone(s), got {len(zidxs)}.")
            buf = bytearray()
            for zi in zidxs:
                if not isinstance(zi, int) or zi < 0 or zi >= len(zones):
                    raise ValueError(f"zone_index {zi} out of range 0..{len(zones) - 1}.")
                z = zones[zi]
                buf.extend([z["raw_controller"], z["location"], z["sequence"]])
            return "response", bytes(buf)

        if ptype == "SelectPosition":
            pos = action.get("position")
            if isinstance(pos, str):
                name_to_bit = {v.lower(): k for k, v in {
                    1: "FaceUpAttack", 2: "FaceDownAttack", 4: "FaceUpDefence", 8: "FaceDownDefence"
                }.items()}
                pos = name_to_bit.get(pos.lower())
            valid_bits = [o["position"] for o in p["options"]]
            if pos not in valid_bits:
                raise ValueError(f"SelectPosition requires position in {valid_bits}.")
            return "response", struct.pack("<i", pos)

        if ptype in ("SortCard", "SortChain"):
            order = action.get("order")
            n = len(p["cards"])
            if not isinstance(order, list) or sorted(order) != list(range(n)):
                raise ValueError(f"{ptype} requires order to be a permutation of 0..{n - 1}.")
            return "response", bytes(order)

        if ptype == "SelectCounter":
            counts = action.get("counts")
            cards = p["cards"]
            if not isinstance(counts, list) or len(counts) != len(cards):
                raise ValueError(f"SelectCounter requires counts list of length {len(cards)}.")
            for i, c in enumerate(counts):
                if not isinstance(c, int) or c < 0 or c > cards[i]["available"]:
                    raise ValueError(f"Invalid count {c} at card {i} (max {cards[i]['available']}).")
            if sum(counts) != p["required_total"]:
                raise ValueError(f"Sum of counts ({sum(counts)}) must equal {p['required_total']}.")
            return "response", b"".join(struct.pack("<H", c) for c in counts)

        if ptype == "RockPaperScissors":
            if action.get("random"):
                import random
                ch = random.choice([1, 2, 3])
            else:
                ch = action.get("choice")
            if ch not in (1, 2, 3):
                raise ValueError("RockPaperScissors requires choice=1 (Scissors), 2 (Rock), 3 (Paper), or random=true.")
            return "response", struct.pack("<i", ch)

        if ptype == "AnnounceRace":
            races = action.get("races", [])
            avail_map = {o["name"].lower(): o["bit"] for o in p["available_races"]}
            avail_bits = {o["bit"] for o in p["available_races"]}
            mask = 0
            cnt = 0
            for r in races:
                bit = avail_map.get(r.lower()) if isinstance(r, str) else r
                if bit not in avail_bits or (mask & bit):
                    raise ValueError(f"Invalid or duplicate race '{r}'.")
                mask |= bit
                cnt += 1
            if cnt != p["count"]:
                raise ValueError(f"AnnounceRace requires exactly {p['count']} race(s).")
            return "response", struct.pack("<I", mask)

        if ptype == "AnnounceAttrib":
            attrs = action.get("attributes", [])
            avail_map = {o["name"].lower(): o["bit"] for o in p["available_attributes"]}
            avail_bits = {o["bit"] for o in p["available_attributes"]}
            mask = 0
            cnt = 0
            for a in attrs:
                bit = avail_map.get(a.lower()) if isinstance(a, str) else a
                if bit not in avail_bits or (mask & bit):
                    raise ValueError(f"Invalid or duplicate attribute '{a}'.")
                mask |= bit
                cnt += 1
            if cnt != p["count"]:
                raise ValueError(f"AnnounceAttrib requires exactly {p['count']} attribute(s).")
            return "response", struct.pack("<I", mask)

        if ptype == "AnnounceCard":
            cid = action.get("card_id")
            if not isinstance(cid, int) or cid <= 0:
                raise ValueError("AnnounceCard requires positive integer card_id.")
            card = self.db.cards.get(cid)
            if card is None or not is_declarable(card, p["opcodes"]):
                raise ValueError(f"Card {cid} is not declarable for the current AnnounceCard opcodes.")
            return "response", struct.pack("<I", cid)

        if ptype == "AnnounceNumber":
            opts = p["options"]
            if "index" in action:
                idx = action["index"]
            elif "number" in action:
                num = action["number"]
                idx = next((o["index"] for o in opts if o["number"] == num), -1)
            else:
                idx = -1
            if not isinstance(idx, int) or idx < 0 or idx >= len(opts):
                raise ValueError(f"AnnounceNumber requires index in 0..{len(opts) - 1}.")
            return "response", struct.pack("<i", idx)

        raise ValueError(f"Unsupported prompt_type '{ptype}'.")

    # ---------- State Snapshot for Agents ----------

    def _attach_hint_to_chain_or_recent(self, hint_text: str) -> None:
        clean = hint_text.strip()
        if not clean:
            return
        if self.chains:
            ch = self.chains[-1]
            if clean not in ch.targets:
                ch.targets.append(clean)
        elif self.lingering_records:
            last_rec = self.lingering_records[-1]
            if last_rec.get("turn") == max(1, self.turn):
                t = last_rec.setdefault("targets", [])
                if clean not in t:
                    t.append(clean)

    def _record_global_hint(self, text: str) -> None:
        clean = text.strip()
        if not clean:
            return
        for h in self.global_hints:
            if h.get("turn") == self.turn and h.get("text") == clean:
                return
        self.global_hints.append({"turn": self.turn, "text": clean})
        if len(self.global_hints) > 16:
            self.global_hints = self.global_hints[-16:]

    def _record_delayed_grave_or_banish_trigger(self, c2: int, to_loc: int, code: int) -> None:
        info = self.db.get_card(code)
        desc = (info.desc or "").strip()
        if not desc:
            return
        if to_loc == CardLocation.GRAVE:
            trig_re = re.compile(
                r"(?:被送去墓地的回合的结束阶段|被破坏(?:并送去墓地)?的回合的结束阶段|sent to the GY.*?this turn.*?End Phase)",
                re.IGNORECASE,
            )
        else:
            trig_re = re.compile(
                r"(?:被)?除外(?:了)?的回合的结束阶段|banished.*?this turn.*?End Phase",
                re.IGNORECASE,
            )
        if not trig_re.search(desc):
            return
        matched: list[str] = []
        for para in re.split(r"[\r\n]+", desc):
            p = para.strip()
            if p and trig_re.search(p):
                matched.append(p)
        if not matched:
            return
        clause = "；".join(matched)
        if len(clause) > 220:
            clause = clause[:217] + "..."
        cur_turn = max(1, self.turn)
        by = "me" if c2 == 0 else "opponent"
        rec: dict[str, Any] = {
            "turn": cur_turn,
            "expire_turn": cur_turn,
            "duration": "until_turn_end",
            "by": by,
            "code": code,
            "name": info.name,
            "source_loc": "Grave" if to_loc == CardLocation.GRAVE else "Removed",
            "trigger_on_move": True,
            "clause": clause,
        }
        for existing in self.lingering_records:
            if (
                existing.get("turn") == cur_turn
                and existing.get("by") == by
                and existing.get("code") == code
                and existing.get("trigger_on_move")
            ):
                return
        self.lingering_records.append(rec)
        if len(self.lingering_records) > 24:
            self.lingering_records = self.lingering_records[-24:]

    def _record_lingering_from_chain(self, item: ChainItem, cost_only: bool = False) -> None:
        if not item.code:
            return
        info = self.db.get_card(item.code)
        desc = (info.desc or "").strip()
        if not desc:
            return

        # When negated/disabled, only preserve temporary-banish costs (e.g. 宇宙耀变龙 / W：P变幻舞夜 / 流天救世星龙 / 潜海奇袭)
        cost_temp_banish_re = re.compile(
            r"(?:可以)?把.*?直到(?:结束阶段|下个?回合的?(?:准备|结束)阶段|下个?准备阶段).*?除外.*?(?:才能发动|发动)|"
            r"直到(?:结束阶段|下个?回合的?(?:准备|结束)阶段|下个?准备阶段).*?除外.*?才能发动|"
            r"banish.*?until the (?:End|Standby) Phase",
            re.IGNORECASE,
        )
        if cost_only and not cost_temp_banish_re.search(desc):
            return

        # Extract clauses with delayed, lingering, restriction, once-per-duel, or granted-immunity semantics
        lingering_kw = re.compile(
            r"(这次决斗中|这场决斗中|本次决斗中|各自的决斗中|发动的决斗中|在决斗中.*?(?:只能|各能|1次)|once per Duel|for the rest of this Duel|rest of this Duel|"
            r"这次主要阶段|这次战斗阶段|本次主要阶段|本次战斗阶段|这个主要阶段|这个阶段中|"
            r"第\d+次的?(?:自己|对方)?的?(?:抽卡|准备|战斗|结束|主要)?(?:阶段|回合)|第\d+回合|下次的?(?:自己|对方)?的?(?:抽卡|准备|战斗|结束|主要)?(?:阶段|回合)|"
            r"用(?:自己|对方)回合计算的第?\d+(?:个)?回合|(?:自己|对方)的\d+(?:个)?回合内|"
            r"跳过|skip.*?(?:Phase|turn)|决斗胜利|"
            r"结束阶段|准备阶段|主要阶段|战斗阶段|回合结束|下个回合|下回合|下次的自己回合|"
            r"这个回合|发动的回合|不能特殊召唤|不能通常召唤|不能召唤|不能进行|不能把|不能从|不能将|不能用|不能发动|不能攻击|不能成为|不会因|不会被|不受.*影响|"
            r"适用|全部破坏|无效并除外|直到.*除外|受到.*?伤害|基本分|回到.*?(?:额外)?卡组|End Phase|Standby Phase|until the end|"
            r"next turn|next of your turns|cannot|for the rest of this turn|unaffected by)",
            re.IGNORECASE,
        )
        opd_kw = re.compile(r"(?:在|各自的)决斗中.*?(?:只能|各能|1次)|once per Duel", re.IGNORECASE)
        hopt_only_re = re.compile(r"^(?:这个卡名|「[^」]+」)的?(?:卡|[^。]*?效果)?1回合(?:各)?只能(?:使用|发动|适用)1次[。]?$")

        def _para_matches_location(para_text: str) -> bool:
            # Do not filter header lines (e.g. "这个卡名的①的效果在决斗中只能使用1次")
            if re.match(r"^(?:这个卡名|「[^」]+」)", para_text) and not re.match(r"^[①②③④⑤⑥]", para_text):
                return True
            loc = item.location
            if loc == CardLocation.HAND:
                if re.search(r"把墓地的这张卡|从(?:自己)?墓地把.*?(?:包含这张卡|这张卡)|这张卡在墓地存在", para_text) and "手卡" not in para_text:
                    return False
                if re.search(r"只要这张卡在(?:场上|怪兽区域)存在", para_text):
                    return False
            elif loc in (CardLocation.GRAVE, CardLocation.REMOVED):
                if re.search(r"(?:把|从)手卡(?:的)?这张卡|把这张卡从手卡", para_text):
                    return False
                if re.search(r"只要这张卡在(?:场上|怪兽区域)存在", para_text):
                    return False
            elif loc & CardLocation.ONFIELD:
                if re.search(r"(?:把|从)手卡(?:的)?这张卡|把这张卡从手卡", para_text):
                    return False
                if re.search(r"从场上离开的场合|把墓地的这张卡|这张卡在墓地存在", para_text) and "场上" not in para_text.replace("从场上离开", ""):
                    return False
            return True

        # Split into paragraphs first so "这次决斗中，以下效果各适用。\n●...\n●..." stays grouped
        paragraphs = [p.strip() for p in re.split(r"[\r\n]+", desc) if p.strip()]
        matched: list[str] = []
        i = 0
        while i < len(paragraphs):
            para = paragraphs[i]
            is_hopt_only = ("决斗中" not in para and "duel" not in para.lower()) and bool(hopt_only_re.match(para))
            if lingering_kw.search(para) and not is_hopt_only and _para_matches_location(para):
                if i + 1 < len(paragraphs) and paragraphs[i + 1].lstrip().startswith("●"):
                    group = [para]
                    j = i + 1
                    while j < len(paragraphs) and paragraphs[j].lstrip().startswith("●"):
                        group.append(paragraphs[j])
                        j += 1
                    matched.append(" ".join(group))
                    i = j
                    continue
                # Skip pure static self-only continuous body lines ("①：这张卡不会被战斗破坏。") unless granted/lingering/OPD
                if (
                    re.search(r"只要这张卡在|^[①②③④⑤]：这张卡不会被", para)
                    and not re.search(
                        r"这个效果特殊召唤|作为.*?素材|这个回合|发动的回合|这次|下个?回合|下次的?自己回合|"
                        r"决斗中|结束阶段|跳过|第\d+次|不能特殊召唤|不能通常召唤|不能召唤|不能进行|不能把|不能发动|不能从",
                        para,
                    )
                ):
                    i += 1
                    continue
                # Within a multi-sentence paragraph, keep sentences relevant to lingering/delayed/restriction/OPD
                sents = [s.strip() for s in re.split(r"。+", para) if s.strip()]
                kept_sents: list[str] = []
                for s in sents:
                    if lingering_kw.search(s):
                        if ("决斗中" not in s and "duel" not in s.lower()) and hopt_only_re.match(s):
                            continue
                        # If a restriction explicitly requires activating from Hand (e.g. 圣王的粉碎 / 灵王的波动), skip when Set on field
                        if (
                            re.search(r"从手卡发动的场合|activated.*from your hand", s, re.IGNORECASE)
                            and item.location != CardLocation.HAND
                        ):
                            continue
                        kept_sents.append(s)
                if kept_sents:
                    matched.append("。".join(kept_sents))
            i += 1
        if not matched:
            return

        summary_clause = "；".join(matched)
        if len(summary_clause) > 260:
            summary_clause = summary_clause[:257] + "..."

        full_match_text = summary_clause
        cur_turn = max(1, self.turn)
        active_phase: Optional[int] = None
        nth_match = re.search(r"第(\d+)次的?(自己|对方)?的?(?:抽卡|准备|战斗|结束|主要)?(?:阶段|回合)", full_match_text)
        nth_total_turn_matches = re.findall(r"第(\d+)回合", full_match_text)
        skip_n_match = re.search(r"(自己|对方)?(?:的)?(?:抽卡|准备|战斗|结束|主要)?阶段跳过(\d+)次", full_match_text)
        counted_turns_match = re.search(
            r"用(自己|对方)回合计算的第?(\d+)(?:个)?回合|(自己|对方)的(\d+)(?:个)?回合内",
            full_match_text,
        )
        if re.search(r"这次决斗中|这场决斗中|本次决斗中|发动的决斗中|for the rest of this Duel|rest of this Duel", full_match_text, re.IGNORECASE):
            expire_turn = 999999
            duration = "rest_of_duel"
        elif opd_kw.search(full_match_text):
            expire_turn = 999999
            duration = "once_per_duel"
        elif counted_turns_match:
            who_cnt = counted_turns_match.group(1) or counted_turns_match.group(3)
            n_turns = max(1, int(counted_turns_match.group(2) or counted_turns_match.group(4)))
            target_lp = item.controller if who_cnt == "自己" else (1 - item.controller)
            if target_lp == self.turn_player:
                expire_turn = cur_turn + 2 * (n_turns - 1)
            else:
                expire_turn = cur_turn + 2 * n_turns - 1
            duration = f"counted_{n_turns}_turns"
        elif skip_n_match:
            n_skip = max(1, int(skip_n_match.group(2)))
            expire_turn = cur_turn + 2 * n_skip
            duration = f"until_skip_{n_skip}"
        elif nth_match:
            n_cnt = max(1, int(nth_match.group(1)))
            who_turn = nth_match.group(2)
            if who_turn == "自己":
                expire_turn = cur_turn + (2 * n_cnt if item.controller == self.turn_player else (2 * n_cnt - 1))
            elif who_turn == "对方":
                expire_turn = cur_turn + ((2 * n_cnt - 1) if item.controller == self.turn_player else 2 * n_cnt)
            else:
                expire_turn = cur_turn + n_cnt
            duration = f"until_nth_phase_{n_cnt}"
        elif nth_total_turn_matches:
            n_total = max(1, max(int(x) for x in nth_total_turn_matches))
            # "以发动的回合为第1回合来计算的第20回合" -> cur_turn + 19
            expire_turn = cur_turn + max(0, n_total - 1)
            duration = f"until_total_turn_{n_total}"
        elif re.search(r"这次主要阶段|这次战斗阶段|本次主要阶段|本次战斗阶段|这个主要阶段|这个阶段中|during this Main Phase|during this Battle Phase", full_match_text, re.IGNORECASE):
            expire_turn = cur_turn
            duration = "until_phase_end"
            active_phase = self.phase
        elif re.search(r"下次的?(自己)(?:的)?(?:抽卡|准备|战斗|结束|主要)?(?:阶段|回合)|跳过下次的?自己|next of your turns|your next turn", full_match_text, re.IGNORECASE):
            # If triggered on own turn N, next own turn is N+2; if triggered on opponent turn N, next own turn is N+1.
            expire_turn = cur_turn + (2 if item.controller == self.turn_player else 1)
            duration = "until_next_own_turn_end"
        elif re.search(r"下次的?(对方)(?:的)?(?:抽卡|准备|战斗|结束|主要)?(?:阶段|回合)|跳过下次的?对方", full_match_text):
            expire_turn = cur_turn + (1 if item.controller == self.turn_player else 2)
            duration = "until_next_opp_turn_end"
        elif re.search(r"直到下个?回合|下个回合|下回合|下次的?(?:抽卡|准备|结束)阶段|next turn", full_match_text, re.IGNORECASE):
            expire_turn = cur_turn + 1
            duration = "until_next_turn_end"
        elif (
            re.search(r"(?:这个效果特殊召唤|作为.*?素材).*?(?:不受.*影响|不会成为.*对象|不会被.*破坏)", full_match_text)
            and not re.search(r"这个回合|直到", full_match_text)
        ):
            expire_turn = cur_turn + 4
            duration = "lingering_protection"
        else:
            expire_turn = cur_turn
            duration = "until_turn_end"

        by = "me" if item.controller == 0 else "opponent"
        is_temp_banish = bool(re.search(
            r"直到(?:结束阶段|下个?回合的?(?:准备|结束)阶段|下个?准备阶段).*?除外|这个效果除外的怪兽.*?特殊召唤|下个回合的准备阶段.*?特殊召唤|banish.*until the (?:End|Standby) Phase",
            full_match_text,
            re.IGNORECASE,
        ))
        returning_codes: list[int] = []
        display_targets: list[str] = list(item.targets)
        if is_temp_banish:
            if item.target_codes:
                returning_codes = list(item.target_codes)
            elif item.cost_banished:
                for lbl, mc in item.cost_banished:
                    if lbl not in display_targets:
                        display_targets.append(lbl)
                    if mc not in returning_codes:
                        returning_codes.append(mc)
            elif re.search(r"这张卡.*?直到结束阶段除外|banish this card until the End Phase", full_match_text, re.IGNORECASE):
                returning_codes = [item.code]
                display_targets.append(f"{by} {item.name or info.name} (Removed)")
        rec: dict[str, Any] = {
            "turn": cur_turn,
            "expire_turn": expire_turn,
            "duration": duration,
            "by": by,
            "code": item.code,
            "name": item.name or info.name,
            "source_loc": format_location(item.location, item.sequence),
            "clause": summary_clause,
        }
        if display_targets:
            rec["targets"] = display_targets
        if is_temp_banish:
            rec["is_temp_banish"] = True
        if returning_codes:
            rec["_returning_codes"] = returning_codes
        if cost_only:
            rec["cost_temp_banish_despite_negate"] = True
        if active_phase is not None:
            rec["active_phase"] = active_phase
        if item.desc:
            rec["effect_desc"] = item.desc
        for existing in self.lingering_records:
            if (
                existing.get("turn") == cur_turn
                and existing.get("by") == by
                and existing.get("code") == item.code
                and existing.get("clause") == summary_clause
            ):
                return
        self.lingering_records.append(rec)
        if len(self.lingering_records) > 20:
            self.lingering_records = self.lingering_records[-20:]

    def _build_lingering_effects_summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        ph: dict[str, list[str]] = {}
        if self.player_hints[0]:
            ph["me"] = list(self.player_hints[0])
        if self.player_hints[1]:
            ph["opponent"] = list(self.player_hints[1])
        if ph:
            out["player_hints"] = ph

        card_applied: list[dict[str, Any]] = []
        for c in self.cards:
            if not (c.location & (CardLocation.ONFIELD | CardLocation.REMOVED)):
                continue
            if not (c.hints or c.disabled or c.targets):
                continue
            owner = "me" if c.controller == 0 else "opponent"
            loc = format_location(c.location, c.sequence)
            cname = c.info.name if (c.code > 0 and c.info.name) else (self.db.get_card(c.code).name if c.code > 0 else "Unknown")
            entry: dict[str, Any] = {"card": f"{owner} {cname} ({loc}, seq={c.sequence})"}
            if c.hints:
                entry["hints"] = list(c.hints)
            if c.disabled:
                entry["disabled"] = True
            if c.targets:
                tlist = []
                for tc, tl, ts in c.targets:
                    tcard = self.gcs_card_get(tc, tl, ts, create=False)
                    tname = tcard.info.name if (tcard and tcard.code > 0 and tcard.info.name) else "Card"
                    tlist.append(f"{'me' if tc == 0 else 'opponent'} {tname} ({format_location(tl, ts)}, seq={ts})")
                entry["targets"] = tlist
            card_applied.append(entry)
        if card_applied:
            out["card_applied"] = card_applied

        active_resolved = []
        for r in self.lingering_records:
            if r.get("expire_turn", 0) >= max(1, self.turn):
                clean_r = {k: v for k, v in r.items() if not k.startswith("_")}
                active_resolved.append(clean_r)
        if active_resolved:
            out["resolved_lingering"] = active_resolved

        # Summarize Grave/Removed cards with delayed or conditional return-to-hand effects
        # (e.g. 赫之圣女, 白之圣女, 随风旅鸟, 不可见之手 诱招天手, 三幻魔的霹雳)
        grave_return_re = re.compile(
            r"(?:结束阶段|准备阶段|存在的状态|被送去墓地).*?(?:墓地的这张卡|这张卡).*?(?:加入手卡|回到.*?手卡)",
            re.IGNORECASE,
        )
        removed_return_re = re.compile(
            r"(?:结束阶段|准备阶段|除外中的状态|除外状态).*?(?:除外的这张卡|这张卡).*?(?:加入手卡|回到.*?手卡)",
            re.IGNORECASE,
        )
        gr_triggers: list[dict[str, Any]] = []
        seen_gr: set[tuple[int, int, int]] = set()
        for c in self.cards:
            if c.code <= 0 or c.location not in (CardLocation.GRAVE, CardLocation.REMOVED):
                continue
            key = (c.controller, c.location, c.code)
            if key in seen_gr:
                continue
            info = c.info if c.info.id else self.db.get_card(c.code)
            desc = (info.desc or "").strip()
            if not desc:
                continue
            rx = grave_return_re if c.location == CardLocation.GRAVE else removed_return_re
            if not rx.search(desc):
                continue
            matched_paras = [p.strip() for p in re.split(r"[\r\n]+", desc) if p.strip() and rx.search(p)]
            if not matched_paras:
                continue
            clause = "；".join(matched_paras)
            if len(clause) > 160:
                clause = clause[:157] + "..."
            seen_gr.add(key)
            entry: dict[str, Any] = {
                "owner": "me" if c.controller == 0 else "opponent",
                "loc": "Grave" if c.location == CardLocation.GRAVE else "Removed",
                "code": c.code,
                "name": info.name,
                "clause": clause,
            }
            if re.search(r"融合怪兽被送去自己墓地", clause) and c.controller in self.fusion_to_grave_this_turn:
                entry["ready_this_end_phase"] = True
            gr_triggers.append(entry)
        if gr_triggers:
            out["grave_removed_triggers"] = gr_triggers

        used_turn: dict[str, list[str]] = {}
        if self.used_this_turn[0]:
            used_turn["me"] = list(self.used_this_turn[0])
        if self.used_this_turn[1]:
            used_turn["opponent"] = list(self.used_this_turn[1])
        if used_turn:
            out["used_this_turn"] = used_turn

        nonzero_counters = {k: v for k, v in self.turn_counters.items() if v > 0}
        if nonzero_counters:
            out["turn_counters"] = nonzero_counters

        if self.global_hints:
            out["global_hints"] = list(self.global_hints)
        return out

    def run_reconcile_audit(self, extra_card_ids: Optional[list[int]] = None) -> dict[str, Any]:
        """Reconcile full duel trace & seen/deck cards against latest-only lingering_effects state."""
        anomalies: list[dict[str, Any]] = []
        checked_codes: set[int] = set()

        # Independent broad semantic matcher for cards that MUST leave an off-field / cross-phase / OPD / restriction trace
        audit_must_track_rx = re.compile(
            r"(这次决斗中|这场决斗中|本次决斗中|各自的决斗中|发动的决斗中|(?:在|各自的)决斗中.*?(?:只能|各能|1次)|once per Duel|"
            r"这次主要阶段|这次战斗阶段|本次主要阶段|本次战斗阶段|这个阶段中|"
            r"第\d+次的?(?:自己|对方)?的?(?:抽卡|准备|战斗|结束|主要)?(?:阶段|回合)|"
            r"下次的?(?:自己|对方)?的?(?:抽卡|准备|战斗|结束|主要)?(?:阶段|回合)|"
            r"用(?:自己|对方)回合计算的第?\d+(?:个)?回合|(?:自己|对方)的\d+(?:个)?回合内|"
            r"直到下个?回合|直到结束阶段|跳过|skip.*?(?:Phase|turn)|"
            r"这个回合，自己(?:不是|不能|以外)|发动的回合，自己(?:不是|不能|以外)|"
            r"被送去墓地的回合的结束阶段|被破坏(?:并送去墓地)?的回合的结束阶段|除外的回合的结束阶段|被除外的回合的结束阶段|"
            r"以发动的回合为第1回合来计算的第\d+回合)",
            re.IGNORECASE,
        )

        # 1) Audit cards actually activated during the duel (chain_solved)
        for tr in self.reconcile_trace:
            if tr.get("op") != "chain_solved":
                continue
            code = int(tr.get("code") or 0)
            if not code:
                continue
            checked_codes.add(code)
            info = self.db.get_card(code)
            desc = (info.desc or "").strip()
            if not desc or not audit_must_track_rx.search(desc):
                continue
            if tr.get("captured"):
                continue
            # Check if restriction only applied when activated from Hand (e.g. 圣王/灵王) while actually activated on Field
            loc = int(tr.get("loc") or 0)
            if loc != CardLocation.HAND and re.search(r"从手卡发动的场合|activated.*from your hand", desc, re.IGNORECASE):
                non_hand = [
                    p.strip() for p in re.split(r"[\r\n]+", desc)
                    if p.strip() and audit_must_track_rx.search(p)
                    and not re.search(r"从手卡发动的场合|activated.*from your hand", p, re.IGNORECASE)
                ]
                if not non_hand:
                    continue
            # Re-check whether location-matched clauses genuinely lack a temporal/lingering clause for this zone
            probe_state = DuelState(self.db)
            probe_state.turn = max(1, int(tr.get("turn") or 1))
            probe_state.turn_player = self.turn_player
            probe_state.phase = self.phase
            probe_state._record_lingering_from_chain(
                ChainItem(1, int(tr.get("player") or 0), loc, 0, code, info.name, "")
            )
            if not probe_state.lingering_records:
                anomalies.append({
                    "kind": "missed_activated_lingering",
                    "code": code,
                    "name": info.name,
                    "turn": tr.get("turn"),
                    "loc": format_location(loc, 0),
                    "reason": "Activated during duel and matched independent temporal/lingering audit regex, but not captured in lingering_records.",
                    "desc": desc[:260],
                })

        # 2) Audit all seen cards + deck cards from replay across realistic activation zones
        candidate_ids: set[int] = set(self._seen_duel_codes)
        for c in self.cards:
            if c.code > 0:
                candidate_ids.add(c.code)
        for cid in self.opponent_seen_cards:
            if cid > 0:
                candidate_ids.add(cid)
        if extra_card_ids:
            for cid in extra_card_ids:
                if cid and cid > 0:
                    candidate_ids.add(int(cid))

        for code in sorted(candidate_ids):
            checked_codes.add(code)
            info = self.db.get_card(code)
            desc = (info.desc or "").strip()
            if not desc or not audit_must_track_rx.search(desc):
                continue
            if "把这张卡从手卡" in desc or "把手卡的这张卡" in desc or "手卡发动" in desc:
                sim_loc = CardLocation.HAND
            elif "把墓地的这张卡" in desc or "这张卡在墓地存在" in desc or "从自己墓地把这张卡" in desc or "墓地的这张卡" in desc or "从场上离开的场合" in desc:
                sim_loc = CardLocation.GRAVE
            elif info.type & 0x6:
                sim_loc = CardLocation.SPELL_ZONE
            else:
                sim_loc = CardLocation.MONSTER_ZONE
            probe = DuelState(self.db)
            probe.turn = max(1, self.turn)
            probe.turn_player = self.turn_player
            probe.phase = self.phase
            probe._record_lingering_from_chain(ChainItem(1, 0, sim_loc, 0, code, info.name, ""))
            # Also check delayed move trigger if Grave/Removed
            if not probe.lingering_records and sim_loc in (CardLocation.GRAVE, CardLocation.REMOVED):
                probe._record_delayed_grave_or_banish_trigger(0, sim_loc, code)
            if not probe.lingering_records:
                if not any(a["code"] == code for a in anomalies):
                    anomalies.append({
                        "kind": "missed_deck_card_lingering",
                        "code": code,
                        "name": info.name,
                        "loc": format_location(sim_loc, 0),
                        "reason": "Seen/deck card matched independent temporal/lingering audit regex, but DuelState did not capture it.",
                        "desc": desc[:260],
                    })

        # 3) Check for stale/expired records that failed cleanup
        cur_t = max(1, self.turn)
        for rec in self.lingering_records:
            exp = rec.get("expire_turn", 0)
            if exp < cur_t:
                anomalies.append({
                    "kind": "stale_lingering_record",
                    "code": rec.get("code"),
                    "name": rec.get("name"),
                    "reason": f"Expired record (expire_turn={exp} < current turn={cur_t}) was not pruned.",
                })

        report = {
            "ok": len(anomalies) == 0,
            "checked_cards": len(checked_codes),
            "trace_events": len(self.reconcile_trace),
            "anomaly_count": len(anomalies),
            "anomalies": anomalies[:20],
        }
        self.last_reconcile_report = report
        return report

    def snapshot(self, since_event_id: int = 0, include_desc: bool = False, compact: bool = False) -> dict[str, Any]:
        def _zone_cards(ctrl: int, loc: int, hide_secret: bool = False, use_compact: bool = False) -> list[dict[str, Any]]:
            lst = [c for c in self.cards if c.controller == ctrl and c.location == loc]
            lst.sort(key=lambda x: x.sequence)
            out = []
            for c in lst:
                if use_compact:
                    cd = c.to_compact_dict(self.db, hide_secret=hide_secret)
                else:
                    cd = c.to_dict(self.db, hide_secret=hide_secret, include_desc=include_desc)
                ovs = self.gcs_overlay_elements(c)
                if ovs:
                    cd["overlay_materials"] = [
                        (o.to_compact_dict(self.db, hide_secret=hide_secret) if use_compact else o.to_dict(self.db, hide_secret=hide_secret))
                        for o in ovs
                    ]
                if c.targets:
                    tlist = []
                    for tc, tl, ts in c.targets:
                        tcard = self.gcs_card_get(tc, tl, ts, create=False)
                        tname = tcard.info.name if (tcard and tcard.code > 0 and tcard.info.name) else "Card"
                        tlist.append(f"{'me' if tc == 0 else 'opponent'} {tname} ({format_location(tl, ts)}, seq={ts})")
                    cd["targets"] = tlist
                out.append(cd)
            return out

        def _count(ctrl: int, loc: int) -> int:
            return sum(1 for c in self.cards if c.controller == ctrl and c.location == loc)

        new_events = [e for e in self.events if e["id"] > since_event_id]
        lobby_data: dict[str, Any]
        if compact and self.stage == "dueling":
            lobby_data = {
                "self_slot": self.self_slot,
                "room_mode": self.room_mode,
                "players": [p.get("name") for p in self.players.values()],
            }
        else:
            lobby_data = {
                "self_slot": self.self_slot,
                "is_host": self.is_host,
                "room_mode": self.room_mode,
                "master_rule": self.master_rule,
                "players": list(self.players.values()),
                "watch_count": self.watch_count,
            }

        snap: dict[str, Any] = {
            "connected": self.connected,
            "stage": self.stage,
            "lobby": lobby_data,
            "duel": {
                "match_score": self.match_score,
                "is_first": self.is_first,
                "turn": self.turn,
                "turn_player": "me" if self.turn_player == 0 else "opponent",
                "phase": PHASE_NAMES.get(self.phase, f"Phase({self.phase})"),
                "lp": {"me": self.lp[0], "opponent": self.lp[1]},
                "time_left": {"me": self.time_left[0], "opponent": self.time_left[1]},
                "ai_name": self.ai_name,
                "cant_check_grave": self.cant_check_grave,
                "win_info": self.win_info,
                "me": {
                    "deck_count": _count(0, CardLocation.DECK),
                    "hand": _zone_cards(0, CardLocation.HAND),
                    "monster_zone": _zone_cards(0, CardLocation.MONSTER_ZONE),
                    "spell_zone": _zone_cards(0, CardLocation.SPELL_ZONE),
                    "grave": _zone_cards(0, CardLocation.GRAVE, use_compact=compact),
                    "removed": _zone_cards(0, CardLocation.REMOVED, use_compact=compact),
                    "extra": _zone_cards(0, CardLocation.EXTRA, use_compact=compact),
                },
                "opponent": {
                    "deck_count": _count(1, CardLocation.DECK),
                    "hand_count": _count(1, CardLocation.HAND),
                    "hand_known": [
                        c.to_dict(self.db, hide_secret=True, include_desc=include_desc)
                        for c in sorted(
                            [x for x in self.cards if x.controller == 1 and x.location == CardLocation.HAND],
                            key=lambda x: x.sequence,
                        )
                        if c.code > 0
                    ],
                    "monster_zone": _zone_cards(1, CardLocation.MONSTER_ZONE, hide_secret=True),
                    "spell_zone": _zone_cards(1, CardLocation.SPELL_ZONE, hide_secret=True),
                    "grave": _zone_cards(1, CardLocation.GRAVE, use_compact=compact),
                    "removed": _zone_cards(1, CardLocation.REMOVED, hide_secret=True, use_compact=compact),
                    "extra_count": _count(1, CardLocation.EXTRA),
                    "extra_faceup": [
                        c.to_dict(self.db, hide_secret=True, include_desc=include_desc)
                        for c in sorted(
                            [x for x in self.cards if x.controller == 1 and x.location == CardLocation.EXTRA],
                            key=lambda x: x.sequence,
                        )
                        if (c.position & CardPosition.FACEUP) and c.code > 0
                    ],
                },
                "chains": [ch.to_dict() for ch in self.chains],
                "lingering_effects": self._build_lingering_effects_summary(),
            },
            "pending_prompt": self.pending_prompt,
            "last_error": self.last_error,
            "retry_count": self.retry_count,
            "replay_count": len(self.replays),
            "last_replay": self.last_replay,
            "latest_event_id": self._event_seq,
            "events": new_events,
            "recent_chat": self.chat_log[-3:] if compact else self.chat_log[-10:],
        }
        if compact:
            snap["compact"] = True
        if self.last_reconcile_report is not None and (self.win_info is not None or self.stage in ("ended", "side_decking")):
            snap["reconcile_report"] = self.last_reconcile_report
        return snap

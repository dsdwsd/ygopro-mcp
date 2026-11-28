from __future__ import annotations

import os
import re
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .enums import (
    SearchCode,
    format_attribute,
    format_link_markers,
    format_race,
    format_type,
)


@dataclass
class CardInfo:
    id: int = 0
    ot: int = 0
    alias: int = 0
    setcode: int = 0
    type: int = 0
    attack: int = 0
    defense: int = 0
    level: int = 0
    lscale: int = 0
    rscale: int = 0
    link_marker: int = 0
    race: int = 0
    attribute: int = 0
    category: int = 0
    name: str = ""
    desc: str = ""
    strings: list[str] = field(default_factory=lambda: [""] * 16)
    setnames: list[str] = field(default_factory=list)

    def clone(self) -> CardInfo:
        return CardInfo(
            id=self.id,
            ot=self.ot,
            alias=self.alias,
            setcode=self.setcode,
            type=self.type,
            attack=self.attack,
            defense=self.defense,
            level=self.level,
            lscale=self.lscale,
            rscale=self.rscale,
            link_marker=self.link_marker,
            race=self.race,
            attribute=self.attribute,
            category=self.category,
            name=self.name,
            desc=self.desc,
            strings=list(self.strings),
            setnames=list(self.setnames),
        )

    def to_summary(self, include_desc: bool = False) -> dict:
        d: dict = {
            "id": self.id,
            "name": self.name or f"Unknown({self.id})",
            "type": format_type(self.type),
        }
        if self.type & 0x1:  # Monster
            d["attribute"] = format_attribute(self.attribute)
            d["race"] = format_race(self.race)
            if self.type & 0x4000000:  # Link
                d["link_rating"] = self.level
                d["link_markers"] = format_link_markers(self.link_marker or self.defense)
                d["atk"] = self.attack
            else:
                d["level_or_rank"] = self.level
                d["atk"] = self.attack
                d["def"] = self.defense
            if self.type & 0x1000000:  # Pendulum
                d["lscale"] = self.lscale
                d["rscale"] = self.rscale
        if self.setnames:
            d["setnames"] = self.setnames
        if include_desc and self.desc:
            d["desc"] = self.desc
        return d


def if_setcard(setcode_filter: int, card_setcode: int) -> bool:
    base = setcode_filter & 0xFFF
    sub = setcode_filter & 0xF000
    val = card_setcode
    while val:
        if (val & 0xFFF) == base and (val & 0xF000 & sub) == sub:
            return True
        val >>= 16
    return False


def is_declarable(card: CardInfo, opcodes: list[int]) -> bool:
    if not opcodes:
        # Without filter, any non-token, non-alias (except Marine Dolphin / Twinkle Moss) card
        if card.id in (78734254, 13857930):
            return True
        return card.alias == 0 and (card.type & 0x4001) != 0x4001

    stack: list[int] = []
    for op in opcodes:
        if op == SearchCode.OPCODE_ADD:
            if len(stack) >= 2:
                b = stack.pop()
                a = stack.pop()
                stack.append(a + b)
        elif op == SearchCode.OPCODE_SUB:
            if len(stack) >= 2:
                b = stack.pop()
                a = stack.pop()
                stack.append(a - b)
        elif op == SearchCode.OPCODE_MUL:
            if len(stack) >= 2:
                b = stack.pop()
                a = stack.pop()
                stack.append(a * b)
        elif op == SearchCode.OPCODE_DIV:
            if len(stack) >= 2:
                b = stack.pop()
                a = stack.pop()
                stack.append(int(a / b) if b != 0 else 0)
        elif op == SearchCode.OPCODE_AND:
            if len(stack) >= 2:
                b = stack.pop()
                a = stack.pop()
                stack.append(1 if (a != 0 and b != 0) else 0)
        elif op == SearchCode.OPCODE_OR:
            if len(stack) >= 2:
                b = stack.pop()
                a = stack.pop()
                stack.append(1 if (a != 0 or b != 0) else 0)
        elif op == SearchCode.OPCODE_NEG:
            if len(stack) >= 1:
                stack.append(-stack.pop())
        elif op == SearchCode.OPCODE_NOT:
            if len(stack) >= 1:
                stack.append(0 if stack.pop() != 0 else 1)
        elif op == SearchCode.OPCODE_ISCODE:
            if len(stack) >= 1:
                code = stack.pop()
                stack.append(1 if code == card.id else 0)
        elif op == SearchCode.OPCODE_ISSETCARD:
            if len(stack) >= 1:
                sc = stack.pop()
                stack.append(1 if if_setcard(sc, card.setcode) else 0)
        elif op == SearchCode.OPCODE_ISTYPE:
            if len(stack) >= 1:
                t = stack.pop()
                stack.append(1 if (t & card.type) > 0 else 0)
        elif op == SearchCode.OPCODE_ISRACE:
            if len(stack) >= 1:
                r = stack.pop()
                stack.append(1 if (r & card.race) > 0 else 0)
        elif op == SearchCode.OPCODE_ISATTRIBUTE:
            if len(stack) >= 1:
                a = stack.pop()
                stack.append(1 if (a & card.attribute) > 0 else 0)
        else:
            stack.append(op)

    if len(stack) != 1 or stack[-1] == 0:
        return False
    if card.id in (78734254, 13857930):
        return True
    if card.alias == 0:
        return (card.type & 0x4001) != 0x4001
    return False


class CardDatabase:
    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir)
        self.cards: dict[int, CardInfo] = {}
        self.strings: dict[tuple[str, int], str] = {}
        self.setnames: dict[int, str] = {}
        self.banlists: dict[str, dict[int, int]] = {}
        self.banlist_names: list[str] = []
        self.loaded = False

    def load(self) -> None:
        if self.loaded:
            return
        zips: list[Path] = []

        exp_dir = self.base_dir / "expansions"
        if exp_dir.is_dir():
            for p in sorted(exp_dir.iterdir()):
                if p.is_file():
                    suf = p.suffix.lower()
                    if suf == ".ypk":
                        zips.append(p)
                    elif suf == ".conf":
                        self._load_conf_text(p.read_text(encoding="utf-8", errors="replace"))
                    elif suf == ".cdb":
                        self._load_cdb(p)

        cdb_dir = self.base_dir / "cdb"
        if cdb_dir.is_dir():
            for p in sorted(cdb_dir.iterdir()):
                if p.is_file():
                    suf = p.suffix.lower()
                    if suf == ".conf":
                        self._load_conf_text(p.read_text(encoding="utf-8", errors="replace"))
                    elif suf == ".cdb":
                        self._load_cdb(p)

        diy_dir = self.base_dir / "diy"
        if diy_dir.is_dir():
            for p in sorted(diy_dir.iterdir()):
                if p.is_file():
                    suf = p.suffix.lower()
                    if suf == ".conf":
                        self._load_conf_text(p.read_text(encoding="utf-8", errors="replace"))
                    elif suf == ".cdb":
                        self._load_cdb(p)

        data_dir = self.base_dir / "data"
        if data_dir.is_dir():
            for p in sorted(data_dir.iterdir()):
                if p.is_file() and p.suffix.lower() == ".zip":
                    zips.append(p)

        for zp in zips:
            if "script" in zp.name.lower():
                continue
            try:
                with zipfile.ZipFile(zp, "r") as zf:
                    for name in zf.namelist():
                        low = name.lower()
                        if low.endswith(".conf"):
                            raw = zf.read(name).decode("utf-8", errors="replace")
                            self._load_conf_text(raw)
                        elif low.endswith(".cdb"):
                            with tempfile.NamedTemporaryFile(suffix=".cdb", delete=False) as tf:
                                tf.write(zf.read(name))
                                tmp_path = tf.name
                            try:
                                self._load_cdb(Path(tmp_path))
                            finally:
                                try:
                                    os.unlink(tmp_path)
                                except OSError:
                                    pass
            except Exception:
                pass

        for strings_path in (self.base_dir / "config" / "strings.conf", self.base_dir / "strings.conf"):
            if strings_path.is_file():
                self._load_conf_text(strings_path.read_text(encoding="utf-8", errors="replace"))

        for lf_path in (
            self.base_dir / "expansions" / "lflist.conf",
            self.base_dir / "config" / "lflist.conf",
            self.base_dir / "lflist.conf",
        ):
            if lf_path.is_file():
                self._load_lflist_text(lf_path.read_text(encoding="utf-8", errors="replace"))

        if self.base_dir.is_dir():
            for p in sorted(self.base_dir.iterdir()):
                if p.is_file():
                    suf = p.suffix.lower()
                    if suf == ".conf" and p.name.lower() not in ("strings.conf", "lflist.conf"):
                        self._load_conf_text(p.read_text(encoding="utf-8", errors="replace"))
                    elif suf == ".cdb":
                        self._load_cdb(p)

        self._update_setnames()
        self.loaded = True

    def _load_lflist_text(self, text: str) -> None:
        cur_name: Optional[str] = None
        for raw_line in text.replace("\r", "").split("\n"):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("!"):
                cur_name = line[1:].strip()
                if cur_name and cur_name not in self.banlists:
                    self.banlists[cur_name] = {}
                    self.banlist_names.append(cur_name)
                continue
            if line.startswith("$"):
                continue
            if cur_name is None:
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            try:
                cid = int(parts[0])
                lim = int(parts[1])
            except ValueError:
                continue
            self.banlists[cur_name][cid] = lim

    def _load_conf_text(self, text: str) -> None:
        for line in text.replace("\r", "").split("\n"):
            if not line.startswith("!") or len(line) <= 1:
                continue
            parts = [tok for tok in line[1:].split(" ") if tok != ""]
            if len(parts) <= 2:
                continue
            region = parts[0]
            raw_code = parts[1]
            try:
                code = int(raw_code, 16) if raw_code.startswith("0x") or raw_code.startswith("0X") else int(raw_code)
            except ValueError:
                continue
            content = " ".join(parts[2:])
            key = (region, code)
            if key not in self.strings:
                self.strings[key] = content
                if region == "setname":
                    self.setnames[code] = content.split("\t")[0]

    def _load_cdb(self, db_path: Path) -> None:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            cur = conn.cursor()
            cur.execute("SELECT datas.*, texts.* FROM datas, texts WHERE datas.id = texts.id;")
            for row in cur.fetchall():
                cid = int(row[0])
                if cid in self.cards:
                    continue
                ot = int(row[1])
                alias = int(row[2])
                if cid == 6218705:
                    alias = 13331639
                setcode = int(row[3]) & 0xFFFFFFFFFFFFFFFF
                ctype = int(row[4])
                atk = int(row[5])
                defn = int(row[6])
                raw_lvl = int(row[7])
                level = raw_lvl & 0xFF
                lscale = (raw_lvl >> 24) & 0xFF
                rscale = (raw_lvl >> 16) & 0xFF
                race = int(row[8])
                attr = int(row[9])
                category = int(row[10])
                name = str(row[12] or "")
                desc = str(row[13] or "")
                strs = [str(row[14 + i] or "") for i in range(16)]
                link_marker = defn if (ctype & 0x4000000) else 0
                self.cards[cid] = CardInfo(
                    id=cid,
                    ot=ot,
                    alias=alias,
                    setcode=setcode,
                    type=ctype,
                    attack=atk,
                    defense=defn,
                    level=level,
                    lscale=lscale,
                    rscale=rscale,
                    link_marker=link_marker,
                    race=race,
                    attribute=attr,
                    category=category,
                    name=name,
                    desc=desc,
                    strings=strs,
                )
        finally:
            conn.close()

    def _update_setnames(self) -> None:
        for card in self.cards.values():
            if card.setcode == 0:
                continue
            names: list[str] = []
            val = card.setcode
            while val:
                chunk = val & 0xFFFF
                if chunk:
                    s = self.setnames.get(chunk)
                    if not s and (chunk & 0xFFF):
                        s = self.setnames.get(chunk & 0xFFF)
                    if s and s not in names:
                        names.append(s)
                val >>= 16
            card.setnames = names

    def get_card(self, code: int) -> CardInfo:
        if code <= 0:
            return CardInfo()
        for offset in range(10):
            c = self.cards.get(code - offset)
            if c is not None:
                return c.clone()
        return CardInfo(id=code, name=f"Unknown({code})")

    def get_string(self, region: str, code: int) -> str:
        return self.strings.get((region, code), "")

    def get_system_string(self, code: int) -> str:
        return self.strings.get(("system", code), "")

    def get_victory_string(self, code: int) -> str:
        return self.strings.get(("victory", code), "") or f"VictoryReason({code})"

    def get_counter_name(self, counter_type: int) -> str:
        return self.strings.get(("counter", counter_type), "") or f"Counter(0x{counter_type:x})"

    def format_desc(self, desc: int) -> str:
        if desc == 0:
            return ""
        if desc < 10000:
            s = self.get_system_string(desc)
            return s if s else f"SystemString({desc})"
        card_id = desc >> 4
        str_idx = desc & 0xF
        card = self.cards.get(card_id)
        if card and 0 <= str_idx < len(card.strings) and card.strings[str_idx]:
            return card.strings[str_idx]
        if card and card.name:
            return f"{card.name} (str[{str_idx}])"
        return f"Desc({desc})"

    def filter_declarable(self, opcodes: list[int], query: str = "", limit: int = 50) -> list[CardInfo]:
        q = query.strip().lower()
        res: list[CardInfo] = []
        for c in self.cards.values():
            if not is_declarable(c, opcodes):
                continue
            if q:
                if q not in c.name.lower() and q != str(c.id) and not any(q in sn.lower() for sn in c.setnames):
                    continue
            res.append(c)
            if len(res) >= limit:
                break
        return res

    def search_cards(
        self,
        query: str = "",
        card_type: Optional[str] = None,
        attribute: Optional[str] = None,
        race: Optional[str] = None,
        level: Optional[int] = None,
        limit: int = 20,
    ) -> list[CardInfo]:
        q = query.strip().lower()
        ct_filter = card_type.strip().lower() if card_type else None
        attr_filter = attribute.strip().lower() if attribute else None
        race_filter = race.strip().lower() if race else None
        results: list[tuple[int, CardInfo]] = []
        for c in self.cards.values():
            if c.type & 0x4000:  # skip tokens by default unless searched by exact id
                if q != str(c.id):
                    continue
            if ct_filter and not any(ct_filter == t.lower() for t in format_type(c.type)):
                continue
            if attr_filter and not any(attr_filter == a.lower() for a in format_attribute(c.attribute)):
                continue
            if race_filter and not any(race_filter == r.lower() for r in format_race(c.race)):
                continue
            if level is not None and c.level != level:
                continue
            rank = 4
            if q:
                nl = c.name.lower()
                if q == str(c.id) or q == nl:
                    rank = 0
                elif q in nl:
                    rank = 1
                elif any(q in sn.lower() for sn in c.setnames):
                    rank = 2
                elif q in c.desc.lower():
                    rank = 3
                else:
                    continue
            results.append((rank, c))
        results.sort(key=lambda x: (x[0], x[1].id))
        return [c for _, c in results[:limit]]

    def list_decks(self) -> list[str]:
        deck_dir = self.base_dir / "deck"
        if not deck_dir.is_dir():
            return []
        return sorted(p.stem for p in deck_dir.iterdir() if p.is_file() and p.suffix.lower() == ".ydk")

    def load_deck(self, deck_name_or_path: str) -> dict[str, list[int]]:
        p = Path(deck_name_or_path)
        if not p.is_file():
            candidate = self.base_dir / "deck" / f"{deck_name_or_path}.ydk"
            if candidate.is_file():
                p = candidate
            else:
                candidate2 = self.base_dir / "deck" / deck_name_or_path
                if candidate2.is_file():
                    p = candidate2
                else:
                    raise FileNotFoundError(f"Deck not found: {deck_name_or_path}")
        main: list[int] = []
        extra: list[int] = []
        side: list[int] = []
        section = "main"
        for raw_line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("#main"):
                section = "main"
            elif line.startswith("#extra"):
                section = "extra"
            elif line.startswith("!side"):
                section = "side"
            elif line.startswith("#") or line.startswith("!"):
                continue
            else:
                try:
                    cid = int(line)
                    if cid > 0:
                        if section == "main":
                            main.append(cid)
                        elif section == "extra":
                            extra.append(cid)
                        elif section == "side":
                            side.append(cid)
                except ValueError:
                    continue
        return {"main": main, "extra": extra, "side": side, "path": str(p)}

    def save_deck(
        self,
        deck_name_or_path: str,
        main: list[int],
        extra: list[int],
        side: Optional[list[int]] = None,
        created_by: str = "ygopro-mcp",
    ) -> str:
        raw = str(deck_name_or_path).strip()
        if not raw:
            raise ValueError("deck_name_or_path must not be empty.")
        cand = Path(raw)
        if cand.is_absolute() or "/" in raw or "\\" in raw:
            out_path = cand if cand.suffix.lower() == ".ydk" else cand.with_suffix(".ydk")
        else:
            stem = raw[:-4] if raw.lower().endswith(".ydk") else raw
            safe_stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", stem).strip(" ._") or "deck"
            out_path = self.base_dir / "deck" / f"{safe_stem}.ydk"

        out_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"#created by {created_by}", "#main"]
        lines.extend(str(int(cid)) for cid in main)
        lines.append("#extra")
        lines.extend(str(int(cid)) for cid in extra)
        lines.append("!side")
        lines.extend(str(int(cid)) for cid in (side or []))
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(out_path.resolve())

    def list_banlists(self) -> list[str]:
        return list(self.banlist_names)

    def check_deck(
        self,
        deck_name_or_path: Optional[str] = None,
        deck_dict: Optional[dict[str, list[int]]] = None,
        banlist: Optional[str] = None,
    ) -> dict:
        if deck_dict is not None:
            main = list(deck_dict.get("main", []))
            extra = list(deck_dict.get("extra", []))
            side = list(deck_dict.get("side", []))
            source = "deck_dict"
        elif deck_name_or_path:
            d = self.load_deck(deck_name_or_path)
            main, extra, side = d["main"], d["extra"], d["side"]
            source = d["path"]
        else:
            raise ValueError("Provide deck_name_or_path or deck_dict.")

        selected_bl: Optional[str] = None
        limits: dict[int, int] = {}
        if self.banlist_names:
            if banlist:
                if banlist in self.banlists:
                    selected_bl = banlist
                else:
                    matches = [b for b in self.banlist_names if banlist.lower() in b.lower()]
                    if not matches:
                        raise ValueError(f"Banlist '{banlist}' not found. Available: {self.banlist_names[:10]}")
                    selected_bl = matches[0]
            else:
                selected_bl = self.banlist_names[0]
            limits = self.banlists[selected_bl]

        violations: list[dict] = []
        if not (40 <= len(main) <= 60):
            violations.append({"reason": "main_count", "detail": f"Main deck count {len(main)} not in 40..60"})
        if len(extra) > 15:
            violations.append({"reason": "extra_count", "detail": f"Extra deck count {len(extra)} > 15"})
        if len(side) > 15:
            violations.append({"reason": "side_count", "detail": f"Side deck count {len(side)} > 15"})

        # Check copy counts (accounting for card aliases)
        alias_counts: dict[int, int] = {}
        alias_example_id: dict[int, int] = {}
        for cid in main + extra + side:
            c = self.get_card(cid)
            key = c.alias if (c.alias and c.alias in self.cards) else cid
            alias_counts[key] = alias_counts.get(key, 0) + 1
            alias_example_id.setdefault(key, cid)

        for key, cnt in alias_counts.items():
            cid = alias_example_id[key]
            c = self.get_card(cid)
            lim = limits.get(key, limits.get(cid, 3))
            if cnt > lim:
                violations.append({
                    "reason": "banlist_limit",
                    "card_id": cid,
                    "name": c.name,
                    "count": cnt,
                    "limit": lim,
                })

        return {
            "ok": len(violations) == 0,
            "source": source,
            "banlist": selected_bl,
            "counts": {"main": len(main), "extra": len(extra), "side": len(side)},
            "violations": violations,
        }

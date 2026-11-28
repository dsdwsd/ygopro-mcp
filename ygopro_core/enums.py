from enum import IntEnum, IntFlag


class CtosMessage(IntEnum):
    RESPONSE = 0x01
    UPDATE_DECK = 0x02
    HAND_RESULT = 0x03
    TP_RESULT = 0x04
    PLAYER_INFO = 0x10
    CREATE_GAME = 0x11
    JOIN_GAME = 0x12
    LEAVE_GAME = 0x13
    SURRENDER = 0x14
    TIME_CONFIRM = 0x15
    CHAT = 0x16
    EXTERNAL_ADDRESS = 0x17
    HS_TO_DUELIST = 0x20
    HS_TO_OBSERVER = 0x21
    HS_READY = 0x22
    HS_NOT_READY = 0x23
    HS_KICK = 0x24
    HS_START = 0x25


class StocMessage(IntEnum):
    GAME_MSG = 0x01
    ERROR_MSG = 0x02
    SELECT_HAND = 0x03
    SELECT_TP = 0x04
    HAND_RESULT = 0x05
    TP_RESULT = 0x06
    CHANGE_SIDE = 0x07
    WAITING_SIDE = 0x08
    DECK_COUNT = 0x09
    CREATE_GAME = 0x11
    JOIN_GAME = 0x12
    TYPE_CHANGE = 0x13
    LEAVE_GAME = 0x14
    DUEL_START = 0x15
    DUEL_END = 0x16
    REPLAY = 0x17
    TIME_LIMIT = 0x18
    CHAT = 0x19
    HS_PLAYER_ENTER = 0x20
    HS_PLAYER_CHANGE = 0x21
    HS_WATCH_CHANGE = 0x22
    TEAMMATE_SURRENDER = 0x23


class PlayerChange(IntEnum):
    OBSERVE = 0x08
    READY = 0x09
    NOT_READY = 0x0A
    LEAVE = 0x0B


class PlayerType(IntEnum):
    OBSERVER = 0x07


class GameMessage(IntEnum):
    RETRY = 1
    HINT = 2
    WAITING = 3
    START = 4
    WIN = 5
    UPDATE_DATA = 6
    UPDATE_CARD = 7
    REQUEST_DECK = 8
    SELECT_BATTLECMD = 10
    SELECT_IDLECMD = 11
    SELECT_EFFECTYN = 12
    SELECT_YESNO = 13
    SELECT_OPTION = 14
    SELECT_CARD = 15
    SELECT_CHAIN = 16
    SELECT_PLACE = 18
    SELECT_POSITION = 19
    SELECT_TRIBUTE = 20
    SORT_CHAIN = 21
    SELECT_COUNTER = 22
    SELECT_SUM = 23
    SELECT_DISFIELD = 24
    SORT_CARD = 25
    SELECT_UNSELECT = 26
    CONFIRM_DECKTOP = 30
    CONFIRM_CARDS = 31
    SHUFFLE_DECK = 32
    SHUFFLE_HAND = 33
    REFRESH_DECK = 34
    SWAP_GRAVE_DECK = 35
    SHUFFLE_SET_CARD = 36
    REVERSE_DECK = 37
    DECK_TOP = 38
    SHUFFLE_EXTRA = 39
    NEW_TURN = 40
    NEW_PHASE = 41
    CONFIRM_EXTRATOP = 42
    MOVE = 50
    POS_CHANGE = 53
    SET = 54
    SWAP = 55
    FIELD_DISABLED = 56
    SUMMONING = 60
    SUMMONED = 61
    SPSUMMONING = 62
    SPSUMMONED = 63
    FLIPSUMMONING = 64
    FLIPSUMMONED = 65
    CHAINING = 70
    CHAINED = 71
    CHAIN_SOLVING = 72
    CHAIN_SOLVED = 73
    CHAIN_END = 74
    CHAIN_NEGATED = 75
    CHAIN_DISABLED = 76
    CARD_SELECTED = 80
    RANDOM_SELECTED = 81
    BECOME_TARGET = 83
    DRAW = 90
    DAMAGE = 91
    RECOVER = 92
    EQUIP = 93
    LPUPDATE = 94
    UNEQUIP = 95
    CARD_TARGET = 96
    CANCEL_TARGET = 97
    PAY_LPCOST = 100
    ADD_COUNTER = 101
    REMOVE_COUNTER = 102
    ATTACK = 110
    BATTLE = 111
    ATTACK_DISABLED = 112
    DAMAGE_STEP_START = 113
    DAMAGE_STEP_END = 114
    MISSED_EFFECT = 120
    BE_CHAIN_TARGET = 121
    CREATE_RELATION = 122
    RELEASE_RELATION = 123
    TOSS_COIN = 130
    TOSS_DICE = 131
    ROCK_PAPER_SCISSORS = 132
    HAND_RESULT = 133
    ANNOUNCE_RACE = 140
    ANNOUNCE_ATTRIB = 141
    ANNOUNCE_CARD = 142
    ANNOUNCE_NUMBER = 143
    CARD_HINT = 160
    TAG_SWAP = 161
    RELOAD_FIELD = 162
    AI_NAME = 163
    SHOW_HINT = 164
    PLAYER_HINT = 165
    MATCH_KILL = 170
    CUSTOM_MSG = 180
    DUEL_WINNER = 200
    SIBYL_CHAT = 230
    SIBYL_REPLAY = 231
    SIBYL_NAME = 235
    SIBYL_QUIT = 236


class CardLocation(IntFlag):
    UNKNOWN = 0x00
    DECK = 0x01
    HAND = 0x02
    MONSTER_ZONE = 0x04
    SPELL_ZONE = 0x08
    GRAVE = 0x10
    REMOVED = 0x20
    EXTRA = 0x40
    OVERLAY = 0x80
    ONFIELD = 0x0C


class CardPosition(IntFlag):
    FACEUP_ATTACK = 0x01
    FACEDOWN_ATTACK = 0x02
    FACEUP_DEFENCE = 0x04
    FACEDOWN_DEFENCE = 0x08
    FACEUP = 0x05
    FACEDOWN = 0x0A
    ATTACK = 0x03
    DEFENCE = 0x0C


class DuelPhase(IntEnum):
    DRAW = 0x01
    STANDBY = 0x02
    MAIN1 = 0x04
    BATTLE_START = 0x08
    BATTLE_STEP = 0x10
    DAMAGE = 0x20
    DAMAGE_CAL = 0x40
    BATTLE = 0x80
    MAIN2 = 0x100
    END = 0x200


class Query(IntFlag):
    CODE = 0x1
    POSITION = 0x2
    ALIAS = 0x4
    TYPE = 0x8
    LEVEL = 0x10
    RANK = 0x20
    ATTRIBUTE = 0x40
    RACE = 0x80
    ATTACK = 0x100
    DEFENCE = 0x200
    BASE_ATTACK = 0x400
    BASE_DEFENCE = 0x800
    REASON = 0x1000
    REASON_CARD = 0x2000
    EQUIP_CARD = 0x4000
    TARGET_CARD = 0x8000
    OVERLAY_CARD = 0x10000
    COUNTERS = 0x20000
    OWNER = 0x40000
    STATUS = 0x80000
    LSCALE = 0x200000
    RSCALE = 0x400000
    LINK = 0x800000


class CardType(IntFlag):
    MONSTER = 0x1
    SPELL = 0x2
    TRAP = 0x4
    NORMAL = 0x10
    EFFECT = 0x20
    FUSION = 0x40
    RITUAL = 0x80
    TRAP_MONSTER = 0x100
    SPIRIT = 0x200
    UNION = 0x400
    DUAL = 0x800
    TUNER = 0x1000
    SYNCHRO = 0x2000
    TOKEN = 0x4000
    QUICK_PLAY = 0x10000
    CONTINUOUS = 0x20000
    EQUIP = 0x40000
    FIELD = 0x80000
    COUNTER = 0x100000
    FLIP = 0x200000
    TOON = 0x400000
    XYZ = 0x800000
    PENDULUM = 0x1000000
    SP_SUMMON = 0x2000000
    LINK = 0x4000000


class CardAttribute(IntFlag):
    EARTH = 0x01
    WATER = 0x02
    FIRE = 0x04
    WIND = 0x08
    LIGHT = 0x10
    DARK = 0x20
    DIVINE = 0x40


class CardRace(IntFlag):
    WARRIOR = 0x1
    SPELLCASTER = 0x2
    FAIRY = 0x4
    FIEND = 0x8
    ZOMBIE = 0x10
    MACHINE = 0x20
    AQUA = 0x40
    PYRO = 0x80
    ROCK = 0x100
    WINDBEAST = 0x200
    PLANT = 0x400
    INSECT = 0x800
    THUNDER = 0x1000
    DRAGON = 0x2000
    BEAST = 0x4000
    BEASTWARRIOR = 0x8000
    DINOSAUR = 0x10000
    FISH = 0x20000
    SEASERPENT = 0x40000
    REPTILE = 0x80000
    PSYCHO = 0x100000
    DIVINE = 0x200000
    CREATORGOD = 0x400000
    WYRM = 0x800000
    CYBERSE = 0x1000000
    ILLUSION = 0x2000000


class SearchCode(IntEnum):
    OPCODE_ADD = 1073741824
    OPCODE_SUB = 1073741825
    OPCODE_MUL = 1073741826
    OPCODE_DIV = 1073741827
    OPCODE_AND = 1073741828
    OPCODE_OR = 1073741829
    OPCODE_NEG = 1073741830
    OPCODE_NOT = 1073741831
    OPCODE_ISCODE = 1073742080
    OPCODE_ISSETCARD = 1073742081
    OPCODE_ISTYPE = 1073742082
    OPCODE_ISRACE = 1073742083
    OPCODE_ISATTRIBUTE = 1073742084


CLIENT_VERSION = 4962  # 0x1362

LOCATION_NAMES = {
    0: "Unknown",
    1: "Deck",
    2: "Hand",
    4: "MonsterZone",
    8: "SpellZone",
    16: "Grave",
    32: "Removed",
    64: "Extra",
    128: "Overlay",
}

POSITION_NAMES = {
    0: "Unknown",
    1: "FaceUpAttack",
    2: "FaceDownAttack",
    4: "FaceUpDefence",
    8: "FaceDownDefence",
}

PHASE_NAMES = {
    0x01: "Draw",
    0x02: "Standby",
    0x04: "Main1",
    0x08: "BattleStart",
    0x10: "BattleStep",
    0x20: "Damage",
    0x40: "DamageCal",
    0x80: "Battle",
    0x100: "Main2",
    0x200: "End",
}

ATTRIBUTE_NAMES = {
    0x01: "EARTH",
    0x02: "WATER",
    0x04: "FIRE",
    0x08: "WIND",
    0x10: "LIGHT",
    0x20: "DARK",
    0x40: "DIVINE",
}

RACE_NAMES = {
    1 << i: name
    for i, name in enumerate([
        "Warrior", "Spellcaster", "Fairy", "Fiend", "Zombie", "Machine",
        "Aqua", "Pyro", "Rock", "WingedBeast", "Plant", "Insect",
        "Thunder", "Dragon", "Beast", "BeastWarrior", "Dinosaur", "Fish",
        "SeaSerpent", "Reptile", "Psychic", "DivineBeast", "CreatorGod",
        "Wyrm", "Cyberse", "Illusion",
    ])
}

TYPE_NAMES = [
    (0x1, "Monster"),
    (0x2, "Spell"),
    (0x4, "Trap"),
    (0x10, "Normal"),
    (0x20, "Effect"),
    (0x40, "Fusion"),
    (0x80, "Ritual"),
    (0x100, "TrapMonster"),
    (0x200, "Spirit"),
    (0x400, "Union"),
    (0x800, "Gemini"),
    (0x1000, "Tuner"),
    (0x2000, "Synchro"),
    (0x4000, "Token"),
    (0x10000, "QuickPlay"),
    (0x20000, "Continuous"),
    (0x40000, "Equip"),
    (0x80000, "Field"),
    (0x100000, "Counter"),
    (0x200000, "Flip"),
    (0x400000, "Toon"),
    (0x800000, "Xyz"),
    (0x1000000, "Pendulum"),
    (0x2000000, "SpSummon"),
    (0x4000000, "Link"),
]

LINK_MARKER_BITS = {
    0x001: "BottomLeft",
    0x002: "Bottom",
    0x004: "BottomRight",
    0x008: "Left",
    0x020: "Right",
    0x040: "TopLeft",
    0x080: "Top",
    0x100: "TopRight",
}


def format_location(loc: int, seq: int = 0) -> str:
    base = loc & ~0x80
    is_overlay = (loc & 0x80) != 0
    if base == 8:
        if seq == 5:
            name = "FieldZone"
        elif seq in (6, 7):
            name = "PendulumZone"
        else:
            name = "SpellZone"
    elif base == 4 and seq in (5, 6):
        name = "ExtraMonsterZone"
    else:
        name = LOCATION_NAMES.get(base, f"Loc({base})")
    return f"{name}[Overlay]" if is_overlay else name


def format_position(pos: int) -> str:
    if pos in POSITION_NAMES:
        return POSITION_NAMES[pos]
    parts = [v for k, v in POSITION_NAMES.items() if k and (pos & k)]
    return "|".join(parts) if parts else f"Pos({pos})"


def format_type(t: int) -> list[str]:
    return [name for bit, name in TYPE_NAMES if t & bit]


def format_attribute(attr: int) -> list[str]:
    return [name for bit, name in ATTRIBUTE_NAMES.items() if attr & bit]


def format_race(race: int) -> list[str]:
    return [name for bit, name in RACE_NAMES.items() if race & bit]


def format_link_markers(mask: int) -> list[str]:
    return [name for bit, name in LINK_MARKER_BITS.items() if mask & bit]

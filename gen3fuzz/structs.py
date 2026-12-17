"""Byte layouts of the game structs gen3fuzz reads and writes.

Layouts follow pret/pokeemerald ``include/pokemon.h``. Everything is
little-endian, as on the GBA.

* ``BattlePokemon`` (0x58 bytes): the unencrypted in-battle copy in
  ``gBattleMons[4]``.
* ``Pokemon`` (100 bytes): a party slot in ``gPlayerParty`` / ``gEnemyParty``,
  whose 48-byte "secure" block is shuffled by ``personality % 24`` and XOR
  encrypted with ``personality ^ otId``.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

NUM_MOVES = 4
NUM_BATTLE_STATS = 8  # HP, Atk, Def, Spe, SpA, SpD, Acc, Eva
POKEMON_NAME_LENGTH = 10
PLAYER_NAME_LENGTH = 7

BATTLE_POKEMON_SIZE = 0x58
BOX_POKEMON_SIZE = 80
POKEMON_SIZE = 100
SECURE_SIZE = 48
SUBSTRUCT_SIZE = 12

# SUBSTRUCT_ORDER[personality % 24][t] = slot (0..3) where substruct type t lives.
# Copied from GetSubstruct() in pret/pokeemerald src/pokemon.c.
SUBSTRUCT_ORDER = (
    (0, 1, 2, 3), (0, 1, 3, 2), (0, 2, 1, 3), (0, 3, 1, 2), (0, 2, 3, 1), (0, 3, 2, 1),
    (1, 0, 2, 3), (1, 0, 3, 2), (2, 0, 1, 3), (3, 0, 1, 2), (2, 0, 3, 1), (3, 0, 2, 1),
    (1, 2, 0, 3), (1, 3, 0, 2), (2, 1, 0, 3), (3, 1, 0, 2), (2, 3, 0, 1), (3, 2, 0, 1),
    (1, 2, 3, 0), (1, 3, 2, 0), (2, 1, 3, 0), (3, 1, 2, 0), (2, 3, 1, 0), (3, 2, 1, 0),
)


def _pack_ivs(ivs: tuple[int, ...], is_egg: int, ability_num: int) -> int:
    word = 0
    for i, iv in enumerate(ivs):
        if not 0 <= iv <= 31:
            raise ValueError(f"IV out of range: {iv}")
        word |= iv << (5 * i)
    return word | (is_egg & 1) << 30 | (ability_num & 1) << 31


def _unpack_ivs(word: int) -> tuple[tuple[int, ...], int, int]:
    ivs = tuple((word >> (5 * i)) & 31 for i in range(6))
    return ivs, (word >> 30) & 1, (word >> 31) & 1


# --------------------------------------------------------------------------
# BattlePokemon (gBattleMons)
# --------------------------------------------------------------------------

_BATTLE_FMT = struct.Struct(
    "<"
    "H"  # 0x00 species
    "5H"  # 0x02 attack, defense, speed, spAttack, spDefense
    "4H"  # 0x0C moves
    "I"  # 0x14 IVs, isEgg, abilityNum
    "8b"  # 0x18 statStages (6 = neutral)
    "B"  # 0x20 ability
    "B"  # 0x21 type1
    "B"  # 0x22 type2
    "B"  # 0x23 unknown
    "4B"  # 0x24 pp
    "H"  # 0x28 hp
    "B"  # 0x2A level
    "B"  # 0x2B friendship
    "H"  # 0x2C maxHP
    "H"  # 0x2E item
    "11s"  # 0x30 nickname
    "B"  # 0x3B ppBonuses
    "8s"  # 0x3C otName
    "I"  # 0x44 experience
    "I"  # 0x48 personality
    "I"  # 0x4C status1
    "I"  # 0x50 status2
    "I"  # 0x54 otId
)
assert _BATTLE_FMT.size == BATTLE_POKEMON_SIZE


@dataclass
class BattlePokemon:
    species: int = 0
    attack: int = 0
    defense: int = 0
    speed: int = 0
    sp_attack: int = 0
    sp_defense: int = 0
    moves: list[int] = field(default_factory=lambda: [0] * NUM_MOVES)
    ivs: tuple[int, ...] = (0,) * 6
    is_egg: int = 0
    ability_num: int = 0
    # Raw game encoding: 0..12, 6 is neutral.
    stat_stages: list[int] = field(default_factory=lambda: [6] * NUM_BATTLE_STATS)
    ability: int = 0
    type1: int = 0
    type2: int = 0
    unknown: int = 0
    pp: list[int] = field(default_factory=lambda: [0] * NUM_MOVES)
    hp: int = 0
    level: int = 0
    friendship: int = 0
    max_hp: int = 0
    item: int = 0
    nickname: bytes = b"\xff" * (POKEMON_NAME_LENGTH + 1)
    pp_bonuses: int = 0
    ot_name: bytes = b"\xff" * (PLAYER_NAME_LENGTH + 1)
    experience: int = 0
    personality: int = 0
    status1: int = 0
    status2: int = 0
    ot_id: int = 0

    def pack(self) -> bytes:
        return _BATTLE_FMT.pack(
            self.species,
            self.attack, self.defense, self.speed, self.sp_attack, self.sp_defense,
            *self.moves,
            _pack_ivs(self.ivs, self.is_egg, self.ability_num),
            *self.stat_stages,
            self.ability, self.type1, self.type2, self.unknown,
            *self.pp,
            self.hp, self.level, self.friendship, self.max_hp, self.item,
            self.nickname, self.pp_bonuses, self.ot_name,
            self.experience, self.personality, self.status1, self.status2, self.ot_id,
        )

    @classmethod
    def unpack(cls, data: bytes) -> "BattlePokemon":
        v = _BATTLE_FMT.unpack(bytes(data[:BATTLE_POKEMON_SIZE]))
        ivs, is_egg, ability_num = _unpack_ivs(v[10])
        return cls(
            species=v[0],
            attack=v[1], defense=v[2], speed=v[3], sp_attack=v[4], sp_defense=v[5],
            moves=list(v[6:10]),
            ivs=ivs, is_egg=is_egg, ability_num=ability_num,
            stat_stages=list(v[11:19]),
            ability=v[19], type1=v[20], type2=v[21], unknown=v[22],
            pp=list(v[23:27]),
            hp=v[27], level=v[28], friendship=v[29], max_hp=v[30], item=v[31],
            nickname=v[32], pp_bonuses=v[33], ot_name=v[34],
            experience=v[35], personality=v[36], status1=v[37], status2=v[38], ot_id=v[39],
        )


# --------------------------------------------------------------------------
# Pokemon (party slot)
# --------------------------------------------------------------------------

_SUB0 = struct.Struct("<HHIBBH")  # species, heldItem, experience, ppBonuses, friendship, filler
_SUB1 = struct.Struct("<4H4B")  # moves, pp
_SUB2 = struct.Struct("<12B")  # 6 EVs, 6 contest stats
_SUB3 = struct.Struct("<BBHII")  # pokerus, metLocation, origin bits, IV word, ribbons word
_BOX_HEAD = struct.Struct("<II10sBB7sBHH")  # personality .. unknown (32 bytes)
_PARTY_TAIL = struct.Struct("<IBBHHHHHHH")  # status .. spDefense (20 bytes)
assert _BOX_HEAD.size + SECURE_SIZE == BOX_POKEMON_SIZE
assert BOX_POKEMON_SIZE + _PARTY_TAIL.size == POKEMON_SIZE


def checksum(secure_plain: bytes) -> int:
    """Sum of the 24 little-endian u16s of the decrypted secure block, mod 2^16."""
    return sum(struct.unpack("<24H", secure_plain)) & 0xFFFF


def crypt_secure(secure: bytes, personality: int, ot_id: int) -> bytes:
    """XOR the secure block with personality ^ otId. Self-inverse."""
    key = (personality ^ ot_id) & 0xFFFFFFFF
    words = struct.unpack("<12I", secure)
    return struct.pack("<12I", *(w ^ key for w in words))


@dataclass
class Pokemon:
    personality: int = 0
    ot_id: int = 0
    nickname: bytes = b"\xff" * POKEMON_NAME_LENGTH
    language: int = 2  # LANGUAGE_ENGLISH
    flags: int = 0  # isBadEgg, hasSpecies, isEgg, blockBoxRS bits
    ot_name: bytes = b"\xff" * PLAYER_NAME_LENGTH
    markings: int = 0
    unknown: int = 0
    # Substruct 0
    species: int = 0
    held_item: int = 0
    experience: int = 0
    pp_bonuses: int = 0
    friendship: int = 0
    filler: int = 0
    # Substruct 1
    moves: list[int] = field(default_factory=lambda: [0] * NUM_MOVES)
    pp: list[int] = field(default_factory=lambda: [0] * NUM_MOVES)
    # Substruct 2
    evs: list[int] = field(default_factory=lambda: [0] * 6)
    contest: list[int] = field(default_factory=lambda: [0] * 6)
    # Substruct 3
    pokerus: int = 0
    met_location: int = 0
    origin: int = 0  # metLevel, metGame, pokeball, otGender bits
    iv_word: int = 0  # IVs, isEgg, abilityNum
    ribbons: int = 0
    # Party-only tail
    status: int = 0
    level: int = 0
    mail: int = 0xFF
    hp: int = 0
    max_hp: int = 0
    attack: int = 0
    defense: int = 0
    speed: int = 0
    sp_attack: int = 0
    sp_defense: int = 0

    @property
    def ivs(self) -> tuple[int, ...]:
        return _unpack_ivs(self.iv_word)[0]

    @property
    def ability_num(self) -> int:
        return _unpack_ivs(self.iv_word)[2]

    def set_ivs(self, ivs: tuple[int, ...], ability_num: int = 0, is_egg: int = 0) -> None:
        self.iv_word = _pack_ivs(ivs, is_egg, ability_num)

    def _secure_plain(self) -> bytes:
        subs = [
            _SUB0.pack(self.species, self.held_item, self.experience,
                       self.pp_bonuses, self.friendship, self.filler),
            _SUB1.pack(*self.moves, *self.pp),
            _SUB2.pack(*self.evs, *self.contest),
            _SUB3.pack(self.pokerus, self.met_location, self.origin,
                       self.iv_word, self.ribbons),
        ]
        order = SUBSTRUCT_ORDER[self.personality % 24]
        slots = [b""] * 4
        for t, slot in enumerate(order):
            slots[slot] = subs[t]
        return b"".join(slots)

    def pack(self) -> bytes:
        plain = self._secure_plain()
        head = _BOX_HEAD.pack(
            self.personality, self.ot_id, self.nickname, self.language, self.flags,
            self.ot_name, self.markings, checksum(plain), self.unknown,
        )
        tail = _PARTY_TAIL.pack(
            self.status, self.level, self.mail, self.hp, self.max_hp,
            self.attack, self.defense, self.speed, self.sp_attack, self.sp_defense,
        )
        return head + crypt_secure(plain, self.personality, self.ot_id) + tail

    @classmethod
    def unpack(cls, data: bytes, verify: bool = True) -> "Pokemon":
        data = bytes(data[:POKEMON_SIZE])
        (personality, ot_id, nickname, language, flags, ot_name, markings,
         stored_sum, unknown) = _BOX_HEAD.unpack_from(data, 0)
        secure = data[_BOX_HEAD.size:BOX_POKEMON_SIZE]
        plain = crypt_secure(secure, personality, ot_id)
        if verify and checksum(plain) != stored_sum:
            raise ValueError(
                f"checksum mismatch: stored {stored_sum:#06x}, computed {checksum(plain):#06x}"
            )
        order = SUBSTRUCT_ORDER[personality % 24]
        sub = [plain[order[t] * SUBSTRUCT_SIZE:(order[t] + 1) * SUBSTRUCT_SIZE] for t in range(4)]
        s0 = _SUB0.unpack(sub[0])
        s1 = _SUB1.unpack(sub[1])
        s2 = _SUB2.unpack(sub[2])
        s3 = _SUB3.unpack(sub[3])
        tail = _PARTY_TAIL.unpack_from(data, BOX_POKEMON_SIZE)
        return cls(
            personality=personality, ot_id=ot_id, nickname=nickname, language=language,
            flags=flags, ot_name=ot_name, markings=markings, unknown=unknown,
            species=s0[0], held_item=s0[1], experience=s0[2], pp_bonuses=s0[3],
            friendship=s0[4], filler=s0[5],
            moves=list(s1[0:4]), pp=list(s1[4:8]),
            evs=list(s2[0:6]), contest=list(s2[6:12]),
            pokerus=s3[0], met_location=s3[1], origin=s3[2], iv_word=s3[3], ribbons=s3[4],
            status=tail[0], level=tail[1], mail=tail[2], hp=tail[3], max_hp=tail[4],
            attack=tail[5], defense=tail[6], speed=tail[7], sp_attack=tail[8], sp_defense=tail[9],
        )

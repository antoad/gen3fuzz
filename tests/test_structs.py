import random
import re
import shutil
import subprocess

import pytest

from gen3fuzz import decomp
from gen3fuzz.structs import (
    BATTLE_POKEMON_SIZE,
    POKEMON_SIZE,
    SUBSTRUCT_ORDER,
    BattlePokemon,
    Pokemon,
    checksum,
    crypt_secure,
)


def random_pokemon(rng: random.Random) -> Pokemon:
    p = Pokemon(
        personality=rng.getrandbits(32),
        ot_id=rng.getrandbits(32),
        nickname=bytes(rng.getrandbits(8) for _ in range(10)),
        species=rng.randrange(1, 440),
        held_item=rng.randrange(0, 375),
        experience=rng.getrandbits(21),
        pp_bonuses=rng.getrandbits(8),
        friendship=rng.getrandbits(8),
        moves=[rng.randrange(0, 355) for _ in range(4)],
        pp=[rng.randrange(0, 64) for _ in range(4)],
        evs=[rng.getrandbits(8) for _ in range(6)],
        contest=[rng.getrandbits(8) for _ in range(6)],
        origin=rng.getrandbits(16),
        ribbons=rng.getrandbits(32),
        status=rng.getrandbits(12),
        level=rng.randrange(1, 101),
        hp=rng.getrandbits(10),
        max_hp=rng.getrandbits(10),
        attack=rng.getrandbits(10),
    )
    p.set_ivs(tuple(rng.randrange(32) for _ in range(6)), ability_num=rng.getrandbits(1))
    return p


def test_substruct_order_is_a_permutation_per_case():
    assert len(SUBSTRUCT_ORDER) == 24
    for order in SUBSTRUCT_ORDER:
        assert sorted(order) == [0, 1, 2, 3]
    assert len(set(SUBSTRUCT_ORDER)) == 24


def test_party_round_trip_every_personality_class():
    rng = random.Random(1)
    for i in range(24 * 20):
        p = random_pokemon(rng)
        p.personality = (p.personality - p.personality % 24 + i % 24) & 0xFFFFFFFF
        data = p.pack()
        assert len(data) == POKEMON_SIZE
        assert Pokemon.unpack(data) == p


def test_party_detects_corruption():
    p = random_pokemon(random.Random(2))
    data = bytearray(p.pack())
    data[40] ^= 0x01  # inside the encrypted block
    with pytest.raises(ValueError, match="checksum"):
        Pokemon.unpack(bytes(data))


def test_encryption_is_self_inverse_and_keyed():
    secure = bytes(range(48))
    enc = crypt_secure(secure, 0x11111111, 0x22222222)
    assert enc != secure
    assert crypt_secure(enc, 0x11111111, 0x22222222) == secure
    # Key is personality ^ otId, so swapping them gives the same ciphertext.
    assert crypt_secure(secure, 0x22222222, 0x11111111) == enc


def test_checksum_is_u16_sum():
    assert checksum(b"\xff\xff" * 24) == (0xFFFF * 24) & 0xFFFF
    assert checksum(b"\x01\x00" + b"\x00" * 46) == 1


def test_party_known_layout():
    # personality % 24 == 1: order (0, 1, 3, 2), so substruct 3 sits in slot 2.
    p = Pokemon(personality=1, ot_id=1, species=0x0006, iv_word=0xAABBCCDD)
    data = p.pack()
    plain = crypt_secure(data[32:80], 1, 1)  # key is 0: plaintext
    assert plain[0:2] == b"\x06\x00"  # species, slot 0
    assert plain[24 + 4:24 + 8] == bytes.fromhex("ddccbbaa")  # IV word in slot 2


def test_battle_pokemon_round_trip():
    rng = random.Random(3)
    for _ in range(200):
        bm = BattlePokemon(
            species=rng.randrange(440),
            attack=rng.getrandbits(16), speed=rng.getrandbits(16),
            moves=[rng.randrange(355) for _ in range(4)],
            ivs=tuple(rng.randrange(32) for _ in range(6)),
            is_egg=rng.getrandbits(1), ability_num=rng.getrandbits(1),
            stat_stages=[rng.randrange(13) for _ in range(8)],
            pp=[rng.randrange(64) for _ in range(4)],
            hp=rng.getrandbits(16), status1=rng.getrandbits(32), status2=rng.getrandbits(32),
            personality=rng.getrandbits(32), ot_id=rng.getrandbits(32),
        )
        data = bm.pack()
        assert len(data) == BATTLE_POKEMON_SIZE
        assert BattlePokemon.unpack(data) == bm


# --------------------------------------------------------------------------
# Checks against the decomp itself
# --------------------------------------------------------------------------


@pytest.mark.decomp
def test_substruct_table_matches_decomp():
    src = decomp.source_path("src/pokemon.c").read_text()
    cases = re.findall(r"SUBSTRUCT_CASE\(\s*(\d+)\s*,(\d),(\d),(\d),(\d)\)", src)
    assert len(cases) == 24
    for n, *order in cases:
        assert SUBSTRUCT_ORDER[int(n)] == tuple(int(x) for x in order)


def _extract(header: str, kind: str, name: str) -> str:
    m = re.search(rf"^{kind} {name}\s*\{{.*?^\}};", header, re.S | re.M)
    assert m, name
    return m.group(0)


C_PRELUDE = """
#include <stdio.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32; typedef int8_t s8;
typedef u8 metloc_u8_t;  // pokeemerald: a u8 map section id
#define MAX_MON_MOVES 4
#define NUM_BATTLE_STATS 8
#define POKEMON_NAME_LENGTH 10
#define PLAYER_NAME_LENGTH 7
#define CONTEST_RIBBON_BITS 3  // include/constants/pokemon.h
#define max(a, b) ((a) >= (b) ? (a) : (b))
"""

C_MAIN = r"""
int main(void) {
    struct BattlePokemon b;
    memset(&b, 0, sizeof b);
    b.species = 0x0102; b.attack = 0x0304; b.defense = 0x0506; b.speed = 0x0708;
    b.spAttack = 0x090a; b.spDefense = 0x0b0c;
    b.moves[0] = 0x0d0e; b.moves[3] = 0x0f10;
    b.hpIV = 1; b.attackIV = 2; b.defenseIV = 3; b.speedIV = 4; b.spAttackIV = 5;
    b.spDefenseIV = 31; b.isEgg = 1; b.abilityNum = 1;
    b.statStages[0] = 6; b.statStages[7] = -1;
    b.ability = 0x11; b.types[0] = 0x12; b.types[1] = 0x13; b.pp[2] = 0x14;
    b.hp = 0x1516; b.level = 0x17; b.friendship = 0x18; b.maxHP = 0x191a; b.item = 0x1b1c;
    b.nickname[0] = 0x1d; b.ppBonuses = 0x1e; b.otName[7] = 0x1f;
    b.experience = 0x20212223; b.personality = 0x24252627; b.status1 = 0x28292a2b;
    b.status2 = 0x2c2d2e2f; b.otId = 0x30313233;
    printf("%zu %zu %zu %zu %zu %zu %zu\n", sizeof(struct BattlePokemon),
           sizeof(struct PokemonSubstruct0), sizeof(struct PokemonSubstruct1),
           sizeof(struct PokemonSubstruct2), sizeof(struct PokemonSubstruct3),
           sizeof(struct BoxPokemon), sizeof(struct Pokemon));
    const unsigned char *p = (const unsigned char *)&b;
    for (size_t i = 0; i < sizeof b; i++) printf("%02x", p[i]);
    printf("\n");
    return 0;
}
"""


@pytest.mark.decomp
@pytest.mark.skipif(shutil.which("cc") is None, reason="needs a C compiler")
def test_struct_layouts_match_decomp(tmp_path):
    """Compile the decomp's own struct definitions and compare bytes with ours.

    The GBA is little-endian ARM with GCC bitfield layout, which the host's
    little-endian GCC reproduces for these structs.
    """
    header = decomp.source_path("include/pokemon.h").read_text()
    parts = [C_PRELUDE]
    m = re.search(r"^#define NUM_SUBSTRUCT_BYTES(?:.*\\\n)*.*$", header, re.M)
    assert m, "NUM_SUBSTRUCT_BYTES"
    parts.append(m.group(0))
    for kind, name in [
        ("struct", "PokemonSubstruct0"), ("struct", "PokemonSubstruct1"),
        ("struct", "PokemonSubstruct2"), ("struct", "PokemonSubstruct3"),
        ("union", "PokemonSubstruct"), ("struct", "BoxPokemon"),
        ("struct", "Pokemon"), ("struct", "BattlePokemon"),
    ]:
        parts.append(_extract(header, kind, name))
    parts.append(C_MAIN)
    src = tmp_path / "layout.c"
    src.write_text("\n".join(parts))
    exe = tmp_path / "layout"
    subprocess.run(["cc", "-o", str(exe), str(src)], check=True)
    sizes, hexbytes = subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout.split("\n")[:2]
    assert sizes.split() == ["88", "12", "12", "12", "12", "80", "100"]

    ours = BattlePokemon(
        species=0x0102, attack=0x0304, defense=0x0506, speed=0x0708,
        sp_attack=0x090A, sp_defense=0x0B0C, moves=[0x0D0E, 0, 0, 0x0F10],
        ivs=(1, 2, 3, 4, 5, 31), is_egg=1, ability_num=1,
        stat_stages=[6, 0, 0, 0, 0, 0, 0, -1],
        ability=0x11, type1=0x12, type2=0x13, pp=[0, 0, 0x14, 0],
        hp=0x1516, level=0x17, friendship=0x18, max_hp=0x191A, item=0x1B1C,
        nickname=b"\x1d" + b"\x00" * 10, pp_bonuses=0x1E, ot_name=b"\x00" * 7 + b"\x1f",
        experience=0x20212223, personality=0x24252627, status1=0x28292A2B,
        status2=0x2C2D2E2F, ot_id=0x30313233,
    )
    assert ours.pack().hex() == hexbytes

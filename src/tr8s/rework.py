"""
A set reworked from the machine's own patterns and kits. See docs/PERFORMANCE.md.

A spec (a NAME.json, kept in $TR8S_SETS/sets; default library/sets) lists 16 slots, each
naming an onboard SOURCE pattern, the set's tempo and a role. Building one slot:

  * the source pattern's blob is copied whole -- every byte this project has not decoded yet
    (sub-steps, flams, probability, per-track and per-variation last step, the fill-ins,
    scatter) comes along unchanged -- then renamed, given the set's tempo, and pointed at the
    slot's own kit;
  * the source pattern's kit is copied whole into the slot's kit, renamed, and its fader
    colours set by role (one scheme across the whole set: ROLE_COLOURS);
  * the kit index equals the pattern slot (8-01 is slot 112 and uses kit 113, shown 1-based).

`plan()` is pure: it works from blobs already read (the survey directory) and says exactly
what would be written. `build()` writes: first one pattern this process owns (the last
slot), so that every kit commit re-points a slot of the set and `Device` repairs it; then
every kit; then every pattern -- kits before patterns, docs/PROTOCOL.md.

A FROM-SCRATCH slot is one with a `beat`: it is written in the spec instead of copied. Its
source is an empty DONOR pattern, one with no hit and no motion in any of its ten blocks
(A-H and both fill-ins), at scale 16 and shuffle 0 (the beat's characters are straight
16ths). Name, tempo, kit, `steps`, `master_prob`, `soften` and the kit
design work as on any slot. Roles, the route through A-H and the rest of what the cue sheet
says are measured from the pattern as built offline, not from the donor.

Any slot may name `intro` and `lead_out`, one variation each (see `route`): the intro opens
the route even without a kick, the lead-out closes it.

`beat` gives 16 characters per variation and instrument: `x` is a hit at velocity 100, `o`
one at 55, `.` none. There is no accent character (accents stay at 100 or below); any other
velocity comes from a `steps` entry. A key is one or more of the letters A-H, and each
variation and instrument is given once across all keys. A two-letter key like "BD" means
variations B and D, but reads like the instrument: use one key per variation, or keys that
cannot be mistaken. There is no key for the two fill-in blocks: fills are never written.

    "beat": {"A": {"BD": "x...............", "CH": "x.x.x.x.x.x.x.x."},
             "B": {"BD": "x...x...x...x...", "SD": "....x.......x..."}}

`line` is optional, needs a `beat`, and writes one pitched line (an 808) as Fine Tune
motion on the slot's `acid` instrument (`melody.write`): 16 notes or rests per key. The beat
gives that instrument no string in a variation the line names. `velocity` is 100 (the
default) or 55, the two levels `melody.write` has in that range; any other value is refused.
For an exact velocity, use a `steps` entry.

    "line": {"inst": "MT", "notes": {"F": "F1 . . . F1 . . . . G#1 . . . . . ."}}

The notes are pitched against the measured root of that instrument's tone
(spec["fm1"]["roots"]): no root is guessed. A note beyond Fine Tune's reach (about 5.2
semitones either way) is refused, never clamped. Until the root is measured (`tr8s roots
SPEC --slot 8-NN`) the slot is planned without the line, its entry says why in
`line_blocked`, and `build` refuses to write its pattern (`kits_only` and `steps_only` still
run).

`steps` entries apply after the beat and the line, so that is where rolls go ("sub": "1/3",
"sub_prob", "velocity"). On a from-scratch slot an entry naming a step with no hit is
refused when the set is planned.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from . import melody
from .device import DeviceError, check_blob, panel_to_slot, slot_to_panel
from .kit import CTRL_BASE, CTRL_SEL, INST_FX_TYPES, REC_STRIDE, TRACKS, Kit, KitError, ctrl_code
from .pattern import (NBLOCKS, PROB_STEP, STEPS, SUB_CODES, VARIATIONS, VELOCITY, VELOCITY_MAX,
                      VELOCITY_NORMAL, Pattern)
from .survey import (BLOCK_NAMES, THIRD_PARTY_KITS, analyse_block, analyse_pattern, inst_fx_dir,
                     inst_fx_name, kit_files)

# The fader palette, confirmed on the panel 2026-11-13 (docs/PROTOCOL.md).
ROLE_COLOURS = {
    "kick": 0,          # red
    "snare": 1,         # orange      snare, clap
    "acid": 2,          # yellow      the pitched line
    "odd1": 3,          # light green the first voice on an odd cycle
    "odd2": 4,          # green       the second
    "light": 5,         # light blue  a tom or perc voice with no special job
    "hat": 6,           # blue        closed hat
    "open": 7,          # dark blue   open hat
    "cymbal": 8,        # purple      crash, ride
    "rim": 9,           # pink        rim, small percussion
    "fx": 10,           # light pink
}
DEFAULT_ROLE = {"BD": "kick", "SD": "snare", "HC": "snare", "CH": "hat", "OH": "open",
                "CC": "cymbal", "RC": "cymbal", "RS": "rim",
                "LT": "light", "MT": "light", "HT": "light"}

# What each role's CTRL knob does, one scheme across the set (2026-11-24, #50). A role
# names one parameter, or one per tone type: Filter Cutoff exists only on sample tones.
_FILTER_OR_DELAY = {"SAMPLE": "FltCutoff", "ACB": "DelaySend"}
ROLE_CTRL = {
    "kick": {"SAMPLE": "FltCutoff", "ACB": "Attack"},
    "acid": {"SAMPLE": "FltCutoff", "ACB": "DelaySend"},
    "snare": "ReverbSend", "rim": "ReverbSend", "cymbal": "ReverbSend", "fx": "ReverbSend",
    "hat": "DelaySend", "open": "DelaySend",
    "odd1": _FILTER_OR_DELAY, "odd2": _FILTER_OR_DELAY, "light": _FILTER_OR_DELAY,
}


class ReworkError(ValueError):
    pass


def sha(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def roles(analysis: dict) -> dict:
    """Each instrument's role in this pattern: a pitched line is the acid voice (the first
    one; any other pitched voice counts as an odd-cycle voice), odd cycles are green."""
    out = dict(DEFAULT_ROLE)
    pitched = [i for i in analysis.get("pitched_motion", []) if i not in ("BD", "SD", "CH", "OH")]
    odd = []
    for item in analysis.get("poly_tracks", []):
        inst = item.split("/")[0]
        if inst not in odd and inst not in ("BD",):
            odd.append(inst)
    if pitched:
        out[pitched[0]] = "acid"
    greens = [i for i in pitched[1:] + odd if out.get(i) != "acid"]
    seen = []
    for i in greens:
        if i not in seen:
            seen.append(i)
    for n, inst in enumerate(seen[:2]):
        out[inst] = "odd1" if n == 0 else "odd2"
    return out


def route(analysis: dict, lead_out: str | None = None, intro: str | None = None) -> list:
    """A playing route through A-H from what each variation measures: lightest with a kick
    first, the kickless (or lightest) one as the break, the densest last. Advice for the cue
    sheet; the pattern itself is not reordered.

    `intro` names the variation that opens the route even without a kick (a hats-only intro
    would otherwise be taken for the break). `lead_out` names the variation that closes it,
    whatever it holds. Each takes part in no other role, and is ignored if it holds nothing."""
    d = {v: b for v, b in analysis["detail"].items() if v in "ABCDEFGH"}
    if not d:
        return []
    first = intro if intro in d else None
    last = lead_out if lead_out in d else None
    pool = [v for v in d if v not in (first, last)]
    kick = {v: "BD" in b["tracks"] for v, b in d.items()}
    hits = {v: b["hits"] for v, b in d.items()}
    breaks = sorted([v for v in pool if not kick[v]], key=lambda v: (hits[v], v))
    rest = sorted([v for v in pool if kick[v]], key=lambda v: (hits[v], v))
    out = []

    def add(v, role):
        out.append({"variation": v, "role": role, "hits": hits[v]})

    intro = first or (rest.pop(0) if rest else None)
    brk, brk_role = None, None
    if breaks:
        brk, brk_role = breaks.pop(0), "break (no kick)"
    elif len(rest) >= 3:
        brk, brk_role = rest.pop(0), "break (mute the kick)"
    mains, tops = rest[:len(rest) // 2], rest[len(rest) // 2:]
    if intro:
        add(intro, "intro")
    for v in mains:
        add(v, "main")
    if brk:
        add(brk, brk_role)
    for n, v in enumerate(tops):
        add(v, "drop" if n == 0 else "peak")
    for v in breaks:
        add(v, "breather (no kick)")
    if last:
        add(last, "lead-out")
    return out


def tune_lines(blob: bytes, minimum: int = 4) -> list:
    """Instruments carrying a Fine Tune line (tune motion on at least `minimum` steps, any block)."""
    from .pattern import NBLOCKS, STEPS
    p = Pattern.from_bytes(blob)
    return [inst for inst in TRACKS
            if sum(p.get_motion(b, inst, st)["tune"] is not None
                   for b in range(NBLOCKS) for st in range(STEPS)) >= minimum]


def tune_offsets(blob: bytes, inst: str | None) -> list:
    """The distinct Fine Tune offsets `inst` carries in the source, in semitones, lowest first."""
    if not inst:
        return []
    from .pattern import NBLOCKS, STEPS
    p = Pattern.from_bytes(blob)
    vals = {p.get_motion(b, inst, st)["tune"] for b in range(NBLOCKS) for st in range(STEPS)}
    return sorted(round(v / FINE_UNITS, 2) for v in vals if v is not None)


def is_sweep(offsets: list, tolerance: float = 0.15) -> bool:
    """Offsets off the semitone grid: a recorded knob sweep, not a melody in any key."""
    return any(abs(o - round(o)) > tolerance for o in offsets)


def load_spec(path) -> dict:
    spec = json.loads(Path(path).read_text())
    slots = spec.get("slots") or []
    if not slots:
        raise ReworkError("the spec has no slots")
    seen = set()
    for i, s in enumerate(slots, 1):
        for k in ("slot", "source", "bpm", "label"):
            if k not in s:
                raise ReworkError(f"slot {i}: missing {k!r}")
        if s["slot"] in seen:
            raise ReworkError(f"slot {s['slot']} appears twice")
        seen.add(s["slot"])
        for n, st in enumerate(s.get("steps") or [], 1):
            check_step_entry(st, f"slot {s['slot']}: steps[{n}]")
        check_route_keys(s)
        if s.get("beat") is not None:
            check_beat(s)
        if s.get("line") is not None:
            check_line(s)
        mp = s.get("master_prob")
        if mp is not None and not (isinstance(mp, int) and not isinstance(mp, bool) and -100 <= mp <= 100):
            raise ReworkError(f"slot {s['slot']}: master_prob is -100..100")
        check_kit_design(s.get("kit"), f"slot {s['slot']}: kit")
    defaults = spec.get("kit_defaults")
    if defaults is not None:
        if not isinstance(defaults, dict):
            raise ReworkError("kit_defaults is an object of design keys")
        check_fx(defaults, "kit_defaults")
    return spec


FX_KEYS = ("fx", "fx_from", "fx_third_party")


def check_kit_design(design, where: str):
    if design is None:
        return
    if not isinstance(design, dict) or not all(isinstance(v, dict) for v in design.values()):
        raise ReworkError(f'{where} is {{instrument: {{"tone": ..., ...}}}}')
    for inst, v in design.items():
        check_fx(v, f"{where} {inst}")


def check_fx(v: dict, where: str):
    """Refuse a design's INST FX keys that cannot mean anything, before any survey is read.
    A key given as null is the same as one left out."""
    if v.get("fx") is not None:
        _check_fx_type(v["fx"], where)
        if v.get("fx_from") is not None:
            raise ReworkError(f"{where}: give fx or fx_from, not both")
    if v.get("fx_third_party") is not None and not isinstance(v["fx_third_party"], bool):
        raise ReworkError(f"{where}: fx_third_party is true or false")


def _check_fx_type(name, where: str):
    if name not in INST_FX_TYPES:
        raise ReworkError(f"{where}: no INST FX type {name!r}; one of {', '.join(INST_FX_TYPES)}")


def resolve_fx(rows: list, type_name: str, inst: str, avoid=(), third_party: bool = False,
               where: str = "") -> dict:
    """
    The donor for a design's `fx`, from the survey's INST FX rows (`survey.inst_fx_dir`), as an
    `fx_from` value. The same instrument position first, then the lowest kit number. Never a
    blank block, a kit in `avoid` (panel numbers: the set's own, which a build overwrites) or,
    unless `third_party`, a third-party kit.
    """
    _check_fx_type(type_name, where)
    good = [r for r in rows if "error" not in r]
    if not good:
        raise ReworkError(f"{where}: no survey read of any kit: run `tr8s survey --read --kinds kit`")
    usable = [r for r in good if r["type"] == type_name and not r["blank"] and r["kit"] not in avoid]
    allowed = [r for r in usable if third_party or not r["third_party"]]
    if not allowed:
        if usable:
            kits = ", ".join(str(n) for n in sorted({r["kit"] for r in usable}))
            raise ReworkError(f"{where}: only third-party kits ({kits}) hold INST FX {type_name}: "
                              'add "fx_third_party": true to use one')
        raise ReworkError(f"{where}: no surveyed kit can donate INST FX {type_name} (blank blocks "
                          "and the set's own kits do not count)")
    best = min(allowed, key=lambda r: (r["inst"] != inst, r["kit"], TRACKS.index(r["inst"])))
    return {"kit": best["kit"], "inst": best["inst"]}


def merge_design(defaults: dict, own: dict) -> dict:
    """An instrument's kit design over the set's defaults. Its own `fx` or `fx_from` replaces a
    default of either, so the two never meet. A null INST FX key is the same as one left out, so
    it does not remove a default; `"fx": "THRU"` switches a default off for one instrument."""
    defaults, own = ({k: v for k, v in d.items() if not (k in FX_KEYS and v is None)}
                     for d in (defaults, own))
    if "fx" in own or "fx_from" in own:
        defaults.pop("fx", None)
        defaults.pop("fx_from", None)
    return {**defaults, **own}


def fx_opt_outs(design, defaults) -> list:
    """The instruments whose own `"fx": "THRU"` only switches a default INST FX off. It reaches
    new kits, like the default it replaces, and sets nothing on the kit the machine holds. An
    `fx_from` is never one, whatever its donor holds: it names a block to set."""
    if all((defaults or {}).get(key) is None for key in ("fx", "fx_from")):
        return []
    return [i for i, v in (design or {}).items() if v.get("fx") == "THRU"]


def sets_own_fx(design: dict, inst: str, fx_off=()) -> bool:
    """Whether an instrument's own design sets an INST FX on the kit the machine holds."""
    return inst not in fx_off and any(design[inst].get(key) is not None for key in ("fx", "fx_from"))


STEP_SETTINGS = ("velocity", "sub", "prob", "sub_prob")
STEP_KEYS = {"vars", "inst", "step", "steps", "add", *STEP_SETTINGS}


def _entry_steps(st: dict) -> list:
    steps = st.get("steps") if "steps" in st else [st.get("step")]
    return steps if isinstance(steps, list) else [steps]


def check_step_entry(st: dict, where: str):
    """
    A spec `steps` entry: which hits get a velocity, sub step (ratchet) or flam, step
    probability or sub step probability. Refused before anything is built.

        {"vars": "CG", "inst": "RS", "step": 15, "sub": "1/3", "sub_prob": 60}
        {"vars": "ADH", "inst": "SD", "steps": [3, 11], "velocity": 55}

    `step`/`steps` are panel numbers, 1-16. Only steps that already hold a hit change,
    unless the entry says `"add": true`. BD on step 1 is never touched.
    """
    if not isinstance(st, dict):
        raise ReworkError(f"{where}: must be an object")
    unknown = set(st) - STEP_KEYS
    if unknown:
        raise ReworkError(f"{where}: unknown keys {sorted(unknown)}")
    v = st.get("vars")
    if not v or not isinstance(v, str) or set(v) - set(VARIATIONS):
        raise ReworkError(f"{where}: vars must be letters from {VARIATIONS}")
    if st.get("inst") not in TRACKS:
        raise ReworkError(f"{where}: inst must be one of {TRACKS}")
    if ("step" in st) == ("steps" in st):
        raise ReworkError(f"{where}: give exactly one of step or steps")
    steps = _entry_steps(st)
    if not steps or not all(isinstance(n, int) and 1 <= n <= STEPS for n in steps):
        raise ReworkError(f"{where}: steps are panel numbers 1-{STEPS}")
    if st["inst"] == "BD" and 1 in steps:
        raise ReworkError(f"{where}: the kick on step 1 is never changed")
    if not any(k in st for k in STEP_SETTINGS):
        raise ReworkError(f"{where}: nothing to set (one of {', '.join(STEP_SETTINGS)})")
    vel = st.get("velocity")
    if vel is not None and not (isinstance(vel, int) and 1 <= vel <= VELOCITY_MAX):
        raise ReworkError(f"{where}: velocity is 1-{VELOCITY_MAX}")
    sub = st.get("sub")
    if sub is not None and sub != "none" and sub not in SUB_CODES:
        raise ReworkError(f"{where}: sub is one of {sorted(SUB_CODES)} or 'none'")
    for k in ("prob", "sub_prob"):
        x = st.get(k)
        if x is not None and not (isinstance(x, int) and 0 <= x <= 100 and x % PROB_STEP == 0):
            raise ReworkError(f"{where}: {k} is 0-100 in steps of {PROB_STEP}")
    if "add" in st and not isinstance(st["add"], bool):
        raise ReworkError(f"{where}: add is true or false")


def apply_steps(p: Pattern, entries: list) -> dict:
    """Apply a slot's `steps` entries. Returns what changed and what was skipped (no hit)."""
    changed, skipped = [], []
    for st in entries or []:
        settings = {k: st[k] for k in STEP_SETTINGS if k in st}
        for var in st["vars"]:
            for n in _entry_steps(st):
                here = f"{var} {st['inst']} {n}"
                cur = p.get_step(var, st["inst"], n - 1)
                kw = dict(settings)
                if not cur["velocity"]:
                    if not st.get("add"):
                        skipped.append(here)
                        continue
                    kw.setdefault("velocity", VELOCITY_NORMAL)
                p.set_step(var, st["inst"], n - 1, **kw)
                changed.append(here)
    return {"changed": changed, "skipped": skipped}


def describe_step_entry(st: dict) -> str:
    what = []
    if "sub" in st:
        what.append("no sub step" if st["sub"] == "none" else
                    "flam" if st["sub"] == "flam" else f"ratchet {st['sub']}")
    if "sub_prob" in st:
        what.append(f"SUB PROB {st['sub_prob']} %")
    if "prob" in st:
        what.append(f"PROB {st['prob']} %")
    if "velocity" in st:
        what.append(f"velocity {st['velocity']}")
    steps = ", ".join(str(n) for n in _entry_steps(st))
    add = " (adds the hit)" if st.get("add") else ""
    return f"{st['inst']} step{'s' if len(_entry_steps(st)) > 1 else ''} {steps} in {st['vars']}: {', '.join(what)}{add}"


# ------------------------------------------------------------------ from-scratch slots

ROUTE_KEYS = ("intro", "lead_out")
BEAT_CHARS = "xo."            # no "X": accents stay at 100 or below
LINE_KEYS = {"inst", "notes", "velocity"}
LINE_VELOCITIES = (VELOCITY["x"], VELOCITY["o"])      # the default first: what melody.write writes


def _check_vars_key(key, where: str):
    if not key or not isinstance(key, str) or set(key) - set(VARIATIONS):
        raise ReworkError(f"{where}: key {key!r} must be letters from {VARIATIONS}")


def check_route_keys(slot: dict):
    """`intro` and `lead_out`: one variation each, two different ones (see `route`)."""
    got = {}
    for k in ROUTE_KEYS:
        v = slot.get(k)
        if v is None:
            continue
        if not isinstance(v, str) or len(v) != 1 or v not in VARIATIONS:
            raise ReworkError(f"slot {slot['slot']}: {k} is one variation, one of {VARIATIONS}")
        got[k] = v
    if len(got) == 2 and len(set(got.values())) == 1:
        raise ReworkError(f"slot {slot['slot']}: intro and lead_out are both {got['intro']}")


def check_beat(slot: dict):
    """A slot's `beat`: {variations: {instrument: 16 characters of BEAT_CHARS}}."""
    where = f"slot {slot['slot']}: beat"
    beat = slot["beat"]
    if not isinstance(beat, dict):
        raise ReworkError(f"{where}: must be an object")
    seen, hits = set(), 0
    for key, tracks in beat.items():
        _check_vars_key(key, where)
        if not isinstance(tracks, dict):
            raise ReworkError(f"{where} {key}: must be an object of instrument: steps")
        for inst, steps in tracks.items():
            if inst not in TRACKS:
                raise ReworkError(f"{where} {key}: {inst!r} is not one of {TRACKS}")
            if not isinstance(steps, str) or len(steps) != STEPS or set(steps) - set(BEAT_CHARS):
                raise ReworkError(f"{where} {key} {inst}: give exactly {STEPS} characters of "
                                  f"{' '.join(BEAT_CHARS)}")
            for var in key:
                if (var, inst) in seen:
                    raise ReworkError(f"{where}: {inst} in variation {var} is given twice")
                seen.add((var, inst))
            hits += STEPS - steps.count(".")
    if not hits:
        raise ReworkError(f"{where}: there is no hit in it")


def check_line(slot: dict):
    """A slot's `line`: {"inst": its acid voice, "notes": {variations: "16 tokens"}, "velocity"?}.
    Call after check_beat."""
    where = f"slot {slot['slot']}: line"
    line, beat = slot["line"], slot.get("beat")
    if beat is None:
        raise ReworkError(f"{where}: a line needs a beat")
    if not isinstance(line, dict):
        raise ReworkError(f"{where}: must be an object")
    unknown = set(line) - LINE_KEYS
    if unknown:
        raise ReworkError(f"{where}: unknown keys {sorted(unknown)}")
    inst = line.get("inst")
    if inst not in TRACKS or inst != slot.get("acid"):
        raise ReworkError(f"{where}: inst must be the slot's acid voice, {slot.get('acid')!r}")
    notes = line.get("notes")
    if not isinstance(notes, dict) or not notes:
        raise ReworkError(f"{where}: notes must be an object of variations: notes")
    seen = set()
    for key, tokens in notes.items():
        _check_vars_key(key, where)
        if not isinstance(tokens, str) or len(tokens.split()) != STEPS:
            raise ReworkError(f"{where} {key}: give exactly {STEPS} notes or rests")
        try:
            melody.parse(tokens)
        except melody.MelodyError as err:
            raise ReworkError(f"{where} {key}: {err}") from None
        for var in key:
            if var in seen:
                raise ReworkError(f"{where}: variation {var} is given twice")
            seen.add(var)
            if any(var in k and inst in tracks for k, tracks in beat.items()):
                raise ReworkError(f"{where}: the beat gives {inst} steps in variation {var}, "
                                  "which the line would replace")
    vel = line.get("velocity")
    if vel is not None and not (isinstance(vel, int) and vel in LINE_VELOCITIES):
        raise ReworkError(f"{where}: velocity is {' or '.join(map(str, LINE_VELOCITIES))}; for an "
                          "exact velocity, use a `steps` entry")


def _line_vars(line: dict) -> list:
    return [v for v in VARIATIONS if any(v in key for key in line["notes"])]


def write_beat(p: Pattern, beat: dict, line: dict | None = None, root: str | None = None):
    """Write a `beat` into `p`, then the `line`, if any, as Fine Tune motion against `root`."""
    for key, tracks in beat.items():
        for var in key:
            for inst, steps in tracks.items():
                p.set_steps(var, inst, steps)
    if not line:
        return
    for key, notes in line["notes"].items():
        for var in key:
            try:
                melody.write(p, var, line["inst"], notes, root, mode="fine",
                             velocity=line.get("velocity", LINE_VELOCITIES[0]), strict=True)
            except melody.MelodyError as err:
                raise ReworkError(f"line, variation {var}: {err}") from None


def beat_root(spec: dict, slot: dict) -> str:
    """The note the line's tone sounds at tune 0, from its measured root. No key is guessed."""
    inst = slot["line"]["inst"]
    tone = ((slot.get("kit") or {}).get(inst) or {}).get("tone")
    if tone is None:
        raise ReworkError(f"the slot's kit names no tone on {inst}, so its line has no root")
    r = _measured((spec.get("fm1") or {}).get("roots") or {}, tone)
    if r is None:
        raise ReworkError(f"the root of {tone!r} is not measured (or not clearly); measure it: "
                          f"`tr8s roots SPEC --slot {slot['slot']}`. No key is guessed")
    return r["note"]


def _check_empty_donor(blob: bytes, where: str):
    p = Pattern.from_bytes(blob)
    used = []
    for blk in range(NBLOCKS):                        # analyse_pattern's "empty" is A-H only
        b = analyse_block(p, blk)
        if b["hits"] or b["motion"]:
            used.append(BLOCK_NAMES[blk])
    if used:
        raise ReworkError(f"{where} is not empty (hits or motion in {' '.join(used)}): a beat is "
                          "written on an empty donor pattern")
    if p.scale != "16" or p.shuffle:                  # the beat's 16 characters are 16th notes, straight
        raise ReworkError(f"{where} has scale {p.scale} and shuffle {p.shuffle}: a beat is written "
                          "in straight 16ths (scale 16, shuffle 0), so its donor must be too")


def _build_scratch(donor: bytes, e: dict) -> bytes:
    """A from-scratch slot's pattern, built offline. A `steps` entry with no hit to change is a
    typo, and refused. While the line is blocked, an entry on one of its notes is not one."""
    trial = dict(e)                                   # build_pattern notes what it did in it
    try:
        p = build_pattern(donor, trial)
    except ReworkError as err:
        raise ReworkError(f"{e['panel']}: {err}") from None
    skipped = (trial.get("steps_applied") or {}).get("skipped") or []
    if e.get("line_blocked"):
        line = e["line"]
        later = {f"{var} {line['inst']} {n}" for key, notes in line["notes"].items() for var in key
                 for n, midi in enumerate(melody.parse(notes), 1) if midi is not None}
        skipped = [x for x in skipped if x not in later]
    if skipped:
        raise ReworkError(f"{e['panel']}: steps change a step with no hit: {', '.join(skipped)}")
    return p.to_bytes()


def _slot(panel: str) -> int:
    b, n = panel.split("-")
    return panel_to_slot(int(b), int(n))


def plan(spec: dict, survey_dir) -> list:
    """Every slot resolved from blobs already on disk; nothing is opened or written."""
    d = Path(survey_dir)
    out = []
    for i, s in enumerate(spec["slots"], 1):
        dst, src = _slot(s["slot"]), _slot(s["source"])
        pf = d / f"pattern_{src:03d}.bin"
        if not pf.exists():
            raise ReworkError(f"{s['slot']}: no survey read of source {s['source']} at {pf}")
        pblob = pf.read_bytes()
        why = check_blob("pattern", pblob)
        if why:
            raise ReworkError(f"{s['slot']}: source {s['source']}: {why}")
        a = analyse_pattern(pblob, src)
        beat = s.get("beat")
        if beat is not None:
            _check_empty_donor(pblob, f"{s['slot']}: source {s['source']}")
        elif a.get("empty"):
            raise ReworkError(f"{s['slot']}: source {s['source']} is empty")
        src_kit = pblob[18] - 1
        name = f"{i:02d} {s['label']}"[:16]
        e = {
            "index": i, "slot": dst, "panel": slot_to_panel(dst), "source": src,
            "source_panel": s["source"], "source_name": a["name"], "source_tempo": a["tempo"],
            "source_sha256": sha(pblob), "name": name, "bpm": s["bpm"], "role": s.get("role", ""),
            "energy": s.get("energy"), "notes": s.get("notes", ""),
            "kit": dst, "kit_panel": dst + 1, "source_kit": src_kit, "source_kit_panel": src_kit + 1,
            "kit_design": s.get("kit"), "ctrl": bool(s.get("ctrl", spec.get("ctrl"))),
            "fx_off": fx_opt_outs(s.get("kit"), spec.get("kit_defaults")),
            "coarse_to_fine": s.get("coarse_to_fine", []),
            "clear_ctrl": s.get("clear_ctrl", []), "acid": s.get("acid"),
            "soften": s.get("soften", spec.get("soften")),
            "keep_lines": s.get("keep_lines", [s["acid"]] if s.get("acid") else []),
            "steps": s.get("steps", []),
            "intro": s.get("intro"), "lead_out": s.get("lead_out"),
            "master_prob": s.get("master_prob"),
            "step_extras": a.get("step_extras", []),       # the source's own: none on an empty donor
        }
        content = pblob                    # the pattern the roles, route and lines are read from
        if beat is not None:
            e.update(beat=beat, line=s.get("line"), from_scratch=True)
            if e["line"]:
                try:
                    e["line_root"] = beat_root(spec, s)
                except ReworkError as err:   # planned without the line: `tr8s roots` plans first
                    e["line_blocked"] = str(err)
            content = _build_scratch(pblob, e)
            a = analyse_pattern(content, src)
            e["sounding"] = [inst for inst in TRACKS
                             if any(inst in b["tracks"] for v, b in a["detail"].items() if v in VARIATIONS)]
        for k in ROUTE_KEYS:
            if s.get(k) and s[k] not in a["detail"]:
                raise ReworkError(f"{s['slot']}: {k} {s[k]} holds no hit in the pattern")
        r = roles(a)
        if s.get("acid"):
            for inst, role in list(r.items()):
                if role == "acid" and inst != s["acid"]:
                    r[inst] = "odd"
            r[s["acid"]] = "acid"
            odd = [i for i in TRACKS if r[i] in ("odd", "odd1", "odd2")]
            for n, inst in enumerate(odd):
                r[inst] = "odd1" if n == 0 else "odd2" if n == 1 else DEFAULT_ROLE[inst]
        e.update({
            "roles": r, "colours": {inst: ROLE_COLOURS[role] for inst, role in r.items()},
            "route": route(a, s.get("lead_out"), s.get("intro")), "blocks": a["blocks"], "poly_tracks": a["poly_tracks"],
            "pitched_motion": a["pitched_motion"],
            "tune_lines": tune_lines(content),
            "tune_offsets": tune_offsets(content, s.get("acid")),
            "shuffle": a.get("shuffle", 0),
        })
        out.append(e)
    kits = [e["kit"] for e in out]
    if len(set(kits)) != len(kits):
        raise ReworkError("two slots would share a kit")
    return out


def _pattern_settings(e: dict) -> str:
    out = "".join(f"; {describe_step_entry(st)}" for st in e.get("steps") or [])
    if e.get("master_prob") is not None:
        out += f"; Master Probability {e['master_prob']:+d} %"
    return out


def made_from(e: dict) -> str:
    """Where a slot's pattern comes from, as the preview and the cue sheet say it."""
    if e.get("from_scratch"):
        return f"written from scratch on the empty {e['source_panel']}"
    return f"copy of {e['source_panel']} {e['source_name']!r}"


def _scratch_settings(e: dict) -> str:
    if not e.get("from_scratch"):
        return ""
    out = f"; hits in {' '.join(e['blocks'])}"
    line = e.get("line")
    if e.get("line_blocked"):
        out += f"; line on {line['inst']} refused: {e['line_blocked']}"
    elif line:
        out += f"; line on {line['inst']} in {' '.join(_line_vars(line))}"
    return out


def writes(entries: list, kits_only: bool = False, steps_only: bool = False,
           fresh_kits: bool = False) -> list:
    if steps_only:
        return [f"pattern {e['panel']}: the machine's current pattern{_pattern_settings(e) or '; nothing to set'}"
                " (--steps-only: read, changed only there, written back)" for e in entries]
    last = max(entries, key=lambda e: e["slot"])
    w = [f"pattern {last['panel']}: rewritten with its own current bytes first (the slot every "
         "kit commit re-points, repaired at once)"]
    for e in entries:
        if e.get("kit_design"):
            what = ("new: " if fresh_kits else "the machine's kit with the spec's tones and settings: ") + \
                ", ".join(f"{i} {t['tone']}" for i, t in e["kit_design"].items())
        else:
            what = f"copy of kit {e['source_kit_panel']} (from {e['source_panel']})"
        ctrl = ", CTRL knobs by role (CTRL Sel = User)" if e.get("ctrl") and e.get("kit_design") else ""
        donors = e.get("fx_donors", {})                # from `design_kits`: `fx` and `fx_from`
        fx = "".join(f", {i} INST FX {x['fx'] + ' ' if x['fx'] else ''}from kit "
                     f"{x['from']['kit']}/{x['from']['inst']}"
                     for i, x in donors.items() if x["from"] and (x["own"] or fresh_kits))
        if not fresh_kits:
            off = e.get("fx_off", ())
            fx += "".join(f", {i} INST FX THRU is not set (only --fresh-kits sets it)" for i in off)
            if any(not x["own"] for i, x in donors.items() if i not in off):
                fx += ", the default INST FX is not set (only --fresh-kits sets it)"
        w.append(f"kit {e['kit_panel']}: {what}; named {e['name']!r}, colours by role{ctrl}{fx}")
    if kits_only:
        return w + ["no pattern content is written (--kits-only)"]
    w += [f"pattern {e['panel']}: {made_from(e)}, named {e['name']!r}, {e['bpm']:g} BPM, kit "
          f"{e['kit_panel']}" + _scratch_settings(e) + _pattern_settings(e)
          for e in entries]
    return w


def build_pattern(src_blob: bytes, e: dict) -> Pattern:
    p = Pattern.from_bytes(src_blob)
    if e.get("beat"):                       # no root, no line (`build` refuses a blocked one)
        write_beat(p, e["beat"], e.get("line") if e.get("line_root") else None, e.get("line_root"))
    if e.get("coarse_to_fine"):
        e["converted"] = coarse_to_fine(p, e["coarse_to_fine"])
    if e.get("clear_ctrl"):
        e["ctrl_cleared"] = clear_ctrl(p, e["clear_ctrl"])
    if e.get("soften") is not None:
        e["softened"] = soften(p, e.get("keep_lines") or [], e["soften"])
    if e.get("steps"):
        e["steps_applied"] = apply_steps(p, e["steps"])
    if e.get("master_prob") is not None:
        p.master_prob = e["master_prob"]
    p.name = e["name"]
    p.tempo = e["bpm"]
    p.kit = e["kit"]
    return p


def build_kit(src_blob: bytes, e: dict) -> Kit:
    k = Kit.from_bytes(src_blob)
    k.name = e["name"]
    for inst in TRACKS:
        k.set_color(inst, e["colours"][inst])
    return k


def build(dev, entries: list, survey_dir, pause: float = 1.5, sleep=time.sleep, log=print,
          designed: dict | None = None, only=None, kits_only: bool = False,
          steps_only: bool = False, fresh_kits: bool = False) -> dict:
    """
    Write the set. Stops at the first failure and says what was done.

    Each source pattern is read again (twice) and must equal its survey read, so a slot that
    changed since the survey is never copied blind. Each source kit is read twice and kept in
    the survey directory.

    `kits_only` writes the kits and no pattern content: the source patterns are not read and
    the patterns are not rebuilt, so edits made on the panel survive. The highest slot's own
    pattern is still rewritten from its own read first, because every kit commit re-points the
    last pattern transferred (docs/PROTOCOL.md).

    A designed kit is written as `patch_kit` of the kit the machine holds, so a panel edit the
    spec does not name survives; `fresh_kits` builds it whole from the base kit instead.

    `steps_only` writes no kit and rebuilds nothing: each slot's current pattern is read, its
    `steps` entries and `master_prob` are applied there, and it is written back only if that
    changed something. A planned step with no hit is reported, not added (unless `add`).

    A chosen from-scratch slot whose line is blocked (`line_blocked`) is refused before the
    machine is read, unless `kits_only` or `steps_only`: neither rebuilds its pattern.
    """
    d = Path(survey_dir)
    if only:
        # Touch these slots (their kit and pattern) and nothing else: no reads, no compares,
        # no restores elsewhere -- the player may be working on the other patterns.
        entries = [e for e in entries if e["panel"] in set(only)]
        if not entries:
            raise ReworkError(f"none of {sorted(only)} is a slot of this set")
    if not (kits_only or steps_only):
        blocked = [f"{e['panel']}: {e['line_blocked']}" for e in entries if e.get("line_blocked")]
        if blocked:
            raise ReworkError("the line cannot be written. " + "; ".join(blocked))
    done = {"owned": None, "kits": [], "patterns": [], "failed": None}

    def fail(stage, e, err):
        done["failed"] = {"stage": stage, "slot": e and e.get("panel"), "error": str(err)}
        log(f"FAILED at {stage} {e and e.get('panel')}: {err}")
        return done

    if steps_only:
        done["skipped"], done["steps_skipped"] = [], {}
        for e in entries:
            try:
                now = dev.read_checked("pattern", e["slot"], twice=True, sleep=sleep)
            except DeviceError as err:
                return fail("read pattern", e, err)
            p = Pattern.from_bytes(now)
            r = apply_steps(p, e.get("steps"))
            if r["skipped"]:
                done["steps_skipped"][e["panel"]] = r["skipped"]
                log(f"pattern {e['panel']}: no hit at {', '.join(r['skipped'])}: left as it is")
            if e.get("master_prob") is not None:
                p.master_prob = e["master_prob"]
            if p.to_bytes() == now:
                done["skipped"].append(f"pattern {e['panel']}")
                log(f"pattern {e['panel']} already holds its settings: skipped")
                sleep(pause)
                continue
            try:
                r = dev.write_pattern(e["slot"], p, commit=True, verify=True)
            except DeviceError as err:
                return fail("pattern", e, err)
            if not r.get("verified"):
                return fail("pattern", e, r)
            done["patterns"].append(e["panel"])
            log(f"pattern {e['panel']}: steps and Master Probability written")
            sleep(pause)
        return done

    src_patterns, src_kits = {}, {}
    for e in entries:
        if kits_only and designed and e["index"] in designed:
            continue                                 # nothing from the source is needed
        try:
            blob = dev.read_checked("pattern", e["source"], twice=True, sleep=sleep)
        except DeviceError as err:
            return fail("read source pattern", e, err)
        if sha(blob) != e["source_sha256"]:
            return fail("read source pattern", e, f"{e['source_panel']} changed since the survey")
        src_patterns[e["index"]] = blob
        sleep(pause)
        if designed and e["index"] in designed:
            log(f"read {e['source_panel']}")
            continue
        if e["source_kit"] not in src_kits:
            try:
                kb = dev.read_checked("kit", e["source_kit"], twice=True, sleep=sleep)
            except DeviceError as err:
                return fail("read source kit", e, err)
            (d / f"kit_{e['source_kit']:03d}.bin").write_bytes(kb)
            src_kits[e["source_kit"]] = kb
            sleep(pause)
        log(f"read {e['source_panel']} and kit {e['source_kit_panel']}")

    last = max(entries, key=lambda e: e["slot"])
    try:
        own = dev.read_checked("pattern", last["slot"], twice=True, sleep=sleep)
        r = dev.write_pattern(last["slot"], Pattern.from_bytes(own), commit=True, verify=True)
    except DeviceError as err:
        return fail("own pattern", last, err)
    if not r.get("verified"):
        return fail("own pattern", last, r)
    done["owned"] = last["panel"]
    sleep(pause)

    def same_kit(a: bytes, b: bytes) -> bool:
        a, b = bytearray(a), bytearray(b)
        for inst in TRACKS:                          # level is the fader's: ignore it
            o = Kit.record_offset(inst) + 4
            a[o] = b[o] = 0
        return a == b

    done["skipped"] = []
    for e in entries:
        kit = designed[e["index"]][0] if designed and e["index"] in designed else \
            build_kit(src_kits[e["source_kit"]], e)
        patches = bool(designed) and e["index"] in designed and not fresh_kits
        try:
            current = dev.read_checked("kit", e["kit"], sleep=sleep)
        except DeviceError as err:
            if patches:                      # writing the designed kit whole would drop panel edits
                return fail("read kit", e, err)
            current = None
        sleep(pause)
        if current is not None and patches:
            kit, what = patch_kit(Kit.from_bytes(current), kit, e.get("kit_design"),
                                  ctrl=bool(e.get("ctrl")), fx_off=e.get("fx_off", ()))
            if what:
                log(f"kit {e['kit_panel']}: {', '.join(what)}")
        if current is not None and same_kit(current, kit.to_bytes()):
            done["skipped"].append(f"kit {e['kit_panel']}")
            log(f"kit {e['kit_panel']} already holds {e['name']}: skipped")
            continue
        try:
            r = dev.write_kit(e["kit"], kit, verify=True)
        except DeviceError as err:
            return fail("kit", e, err)
        if not r.get("verified"):
            return fail("kit", e, r)
        done["kits"].append(e["kit_panel"])
        log(f"kit {e['kit_panel']} written ({e['name']})")
        sleep(pause)

    for e in entries if not kits_only else []:
        want = build_pattern(src_patterns[e["index"]], e)
        try:
            current = dev.read_checked("pattern", e["slot"], sleep=sleep)
        except DeviceError:
            current = None
        sleep(pause)
        if current == want.to_bytes():
            done["skipped"].append(f"pattern {e['panel']}")
            log(f"pattern {e['panel']} already holds {e['name']}: skipped")
            continue
        try:
            r = dev.write_pattern(e["slot"], want, commit=True, verify=True)
        except DeviceError as err:
            return fail("pattern", e, err)
        if not r.get("verified"):
            return fail("pattern", e, r)
        done["patterns"].append(e["panel"])
        log(f"pattern {e['panel']} written ({e['name']}, {e['bpm']:g} BPM, kit {e['kit_panel']})")
        sleep(pause)
    return done


# ------------------------------------------------------------------ pattern operations

FINE_UNITS = 24.3            # Fine Tune motion units per semitone (docs/PROTOCOL.md §4, measured)
COARSE_OFFSET = 24           # Coarse Tune is stored as semitones + 24


def coarse_to_fine(p: Pattern, insts) -> dict:
    """
    Turn Coarse Tune lines (CTRL motion holding semitones + 24) into Fine Tune motion, so the
    line plays whatever the instrument's CTRL knob is assigned to. Fine Tune spans about ±5
    semitones: a note outside that is folded by an octave, then clamped. Every block,
    A-H and both fill-ins. Returns how many steps moved and how many were folded or clamped.
    """
    from .pattern import NBLOCKS, STEPS
    moved = folded = clamped = 0
    for blk in range(NBLOCKS):
        for inst in insts:
            for s in range(STEPS):
                m = p.get_motion(blk, inst, s)
                if m["ctrl"] is None or not 0 <= m["ctrl"] <= 48:
                    continue
                semis = m["ctrl"] - COARSE_OFFSET
                if semis > 5:
                    semis -= 12
                    folded += 1
                elif semis < -5:
                    semis += 12
                    folded += 1
                units = int(round(semis * FINE_UNITS))
                if not -128 <= units <= 127:
                    units = max(-128, min(127, units))
                    clamped += 1
                o = p._motion_offset(blk, inst, s)
                p.raw[o + 2] = 0
                p.raw[o + 3] &= ~0x09 & 0xFF
                p.set_motion(blk, inst, s, tune=units)
                moved += 1
    return {"moved": moved, "folded": folded, "clamped": clamped}


def soften(p: Pattern, keep, scale: float = 0.25) -> dict:
    """
    Make the motion the sources carry subtle on every instrument not in `keep` (the melodic
    voices, whose lines would go out of key if scaled): Fine Tune motion is scaled by `scale`
    (a step that rounds to 0 loses its tune motion), and the 0x40 lane (byte +1, presumably
    decay; values are absolute 0-255, so it cannot be scaled safely) is cleared. Other lanes
    are left alone. Every block, A-H and both fill-ins.
    """
    from .pattern import NBLOCKS, STEPS
    scaled = cleared = decay = 0
    for blk in range(NBLOCKS):
        for inst in TRACKS:
            if inst in keep:
                continue
            for st in range(STEPS):
                o = p._motion_offset(blk, inst, st)
                m = p.raw[o + 3]
                if m & 0x80:
                    t = int(round((p.raw[o] - 128) * scale))
                    if t:
                        p.raw[o] = (t + 128) & 0xFF
                        scaled += 1
                    else:
                        p.raw[o] = 0
                        p.raw[o + 3] &= ~0x80 & 0xFF
                        cleared += 1
                if p.raw[o + 3] & 0x40:
                    p.raw[o + 1] = 0
                    p.raw[o + 3] &= ~0x40 & 0xFF
                    decay += 1
    return {"scaled": scaled, "cleared": cleared, "decay_cleared": decay}


def clear_ctrl(p: Pattern, insts) -> int:
    """Remove CTRL motion (keep any Fine Tune motion) on these instruments, every block."""
    from .pattern import NBLOCKS, STEPS
    n = 0
    for blk in range(NBLOCKS):
        for inst in insts:
            for s in range(STEPS):
                o = p._motion_offset(blk, inst, s)
                if p.raw[o + 3] & 0x09:
                    p.raw[o + 2] = 0
                    p.raw[o + 3] &= ~0x09 & 0xFF
                    n += 1
    return n


# ------------------------------------------------------------------ kits from scratch

def tone_index(tones: dict) -> dict:
    """name -> (id, type) from a survey tones.json; the first id wins on a repeated name."""
    out = {}
    for k, t in sorted(tones.items(), key=lambda kv: int(kv[0])):
        if t["name"] and t["name"] not in out:
            out[t["name"]] = (int(k), t["type"])
    return out


KIT_SPEC_FIELDS = ("tune", "decay", "pan", "reverb", "delay")


def patch_kit(current: Kit, designed: Kit, design: dict, ctrl: bool = False, fx_off=()) -> tuple:
    """
    The machine's kit with the spec applied, and nothing else: the name and fader colours from the
    design; an instrument whose tone changes takes the designed record (its fader level kept); one
    that keeps its tone gets only the spec's fields (tune, decay, pan, sends). With `ctrl`, CTRL Sel
    and the per-instrument CTRL assignments come from the design too. Everything else stays as the
    machine holds it: LFO, INST FX, sample parameters, whatever was set on the panel. An
    instrument whose own design names `fx` or `fx_from` takes the designed INST FX block as well;
    one named only in `kit_defaults` does not, nor does one in `fx_off` (see `fx_opt_outs`).
    Returns (kit, what changed).
    """
    k = current.copy()
    k.name = designed.name
    changed = []
    if ctrl and k.raw[CTRL_SEL:CTRL_BASE + len(TRACKS)] != designed.raw[CTRL_SEL:CTRL_BASE + len(TRACKS)]:
        k.raw[CTRL_SEL:CTRL_BASE + len(TRACKS)] = designed.raw[CTRL_SEL:CTRL_BASE + len(TRACKS)]
        changed.append("CTRL map")
    for inst in TRACKS:
        k.set_color(inst, designed.color(inst))
        if inst not in (design or {}):
            continue
        if sets_own_fx(design, inst, fx_off) and k.inst_fx(inst) != designed.inst_fx(inst):
            k.set_inst_fx(inst, designed.inst_fx(inst))
            changed.append(f"{inst} INST FX")
        if k.get(inst, "tone") != designed.get(inst, "tone"):
            o = Kit.record_offset(inst)
            level = k.raw[o + 4]
            k.raw[o:o + REC_STRIDE] = designed.raw[o:o + REC_STRIDE]
            k.raw[o + 4] = level
            changed.append(f"{inst} tone")
            continue
        for f in KIT_SPEC_FIELDS:
            if k.get(inst, f) != designed.get(inst, f):
                k.set(inst, f, designed.get(inst, f))
                changed.append(f"{inst} {f}")
    return k, changed


def design_kit(base: Kit, donors: dict, design: dict, tones: dict, name: str, colours: dict) -> tuple:
    """
    A new kit: the blank DEFAULT kit's records for modelled (ACB) tones, a working sample
    record (from `donors`, instrument -> Kit) for every SAMPLE tone, then the designed tone,
    tune, decay, pan and sends per instrument. Returns (kit, notes).
    """
    k = base.copy()
    k.name = name
    idx = tone_index(tones)
    notes = []
    for inst in TRACKS:
        spec = design.get(inst)
        if spec:
            if spec["tone"] not in idx:
                raise ReworkError(f"{name}/{inst}: no tone named {spec['tone']!r} on the machine")
            tid, ttype = idx[spec["tone"]]
            if ttype == "SAMPLE":
                donor = donors.get(inst) or donors.get("*")      # same position first
                if donor is None:
                    raise ReworkError(f"{name}/{inst}: {spec['tone']!r} is a sample and there is no donor")
                k.inherit_record(inst, donor[0], donor[1])
                notes.append(f"{inst}: sample record from {donor[0].name.strip()}/{donor[1]}")
            k.set(inst, "tone", tid)
            k.set(inst, "tune", spec.get("tune", 0))
            k.set(inst, "decay", spec.get("decay", 128))
            k.set(inst, "pan", spec.get("pan", 0))
            k.set(inst, "reverb", spec.get("reverb", 0))
            k.set(inst, "delay", spec.get("delay", 0))
            k.set(inst, "lfo", 0)
        k.set_color(inst, colours[inst])
    return k, notes


def sample_donors(survey_dir, tones: dict, avoid=()) -> dict:
    """
    Working sample records from kits already read in the survey directory: instrument ->
    (Kit, instrument), preferring the same instrument position, plus "*" for any.

    A record qualifies when it holds a SAMPLE tone and its sample-parameter bytes are set.
    Only records whose bytes +28..+41 match the most common such block are used: those bytes
    are copied whole into the new instrument, and a few records carry unusual values there
    (+37, which reads 255 on nearly every sample instrument, is 0 or 35 on some), which would
    make every tone given that record dark or quiet. Kits listed in `avoid` (1-based, e.g.
    third-party ones) are never used.
    """
    from collections import Counter
    from .kit import Kit
    found = []
    for n, f in kit_files(survey_dir):
        if n is None or n in avoid:
            continue
        blob = f.read_bytes()
        if check_blob("kit", blob):
            continue
        k = Kit.from_bytes(blob)
        for inst in TRACKS:
            t = tones.get(str(k.get(inst, "tone")))
            if t and t["type"] == "SAMPLE" and k.has_sample_params(inst):
                o = k.record_offset(inst)
                found.append((bytes(k.raw[o + 28:o + 42]), k, inst))
    if not found:
        return {}
    usual = Counter(sig for sig, _, _ in found).most_common(1)[0][0]
    out = {}
    for sig, k, inst in found:
        if sig == usual:
            out.setdefault(inst, (k, inst))
            out.setdefault("*", (k, inst))
    return out


def design_kits(spec: dict, entries: list, survey_dir, fresh_kits: bool = False) -> dict:
    """
    Every slot's new kit, built offline: index -> (Kit, notes). {} when no slot designs one.
    Each design's `fx` is resolved to a donor here, or refused, and every INST FX donor is kept
    on its entry as `fx_donors` for the preview, replacing what an earlier call left there; a
    call that is refused leaves none on any entry.
    Without `fresh_kits` an INST FX that comes from `kit_defaults` alone is not looked up, nor
    is a THRU that only switches a default off: `patch_kit` writes neither, so one nothing can
    give does not stop that build. `plan` needs no donor: the cue sheet, the FM-1 and `roots`
    work without any kit read.
    """
    from .kit import Kit
    for e in entries:
        e.pop("fx_donors", None)
    if not any(e.get("kit_design") for e in entries):
        return {}                                       # plain copies need no tone list or base kit
    d = Path(survey_dir)
    if "base_kit" not in spec:
        raise ReworkError("the spec designs kits but names no base_kit")
    if not (d / "tones.json").is_file():
        raise ReworkError(f"no tone list at {d / 'tones.json'}: run `tr8s survey --read --kinds tone`")
    tones = json.loads((d / "tones.json").read_text())
    base_file = d / f"kit_{spec['base_kit'] - 1:03d}.bin"
    if not base_file.is_file():
        raise ReworkError(f"no survey read of the base kit at {base_file}")
    base = Kit.from_bytes(base_file.read_bytes())
    if base.name.strip() != "DEFAULT":
        raise ReworkError(f"base kit {base_file} is {base.name!r}, expected the blank DEFAULT kit")
    donors = sample_donors(d, tones, avoid=THIRD_PARTY_KITS)
    defaults = spec.get("kit_defaults") or {}
    own_kits = {e["kit_panel"] for e in entries}
    fx_rows = None
    out = {}
    found = {}                                          # index -> fx_donors, until none is refused
    for e in entries:
        if not e.get("kit_design"):
            continue
        design = {i: merge_design(defaults, v) for i, v in e["kit_design"].items()}
        out[e["index"]] = design_kit(base, donors, design, tones, e["name"], e["colours"])
        for inst, v in design.items():
            name, src = v.get("fx"), v.get("fx_from")
            if name is None and src is None:
                continue
            own = sets_own_fx(e["kit_design"], inst, e.get("fx_off", ()))
            if not (own or fresh_kits):
                found.setdefault(e["index"], {})[inst] = {"fx": name, "own": False, "from": None}
                continue
            if name is not None:
                if fx_rows is None:
                    fx_rows = inst_fx_dir(d)
                src = resolve_fx(fx_rows, name, inst, avoid=own_kits,
                                 third_party=v.get("fx_third_party", False),
                                 where=f"{e['panel']}: kit {inst}")
            out[e["index"]][1].append(apply_fx_from(out[e["index"]][0], inst, src, d, e["name"]))
            found.setdefault(e["index"], {})[inst] = {"fx": name, "own": own, "from": src}
        if e.get("ctrl"):
            k, notes = out[e["index"]]
            notes.extend(apply_ctrl(k, e["roles"], tones, e["name"]))
    for e in entries:
        if e["index"] in found:
            e["fx_donors"] = found[e["index"]]
    return out


def apply_fx_from(k: Kit, inst: str, src: dict, survey_dir, name: str = "") -> str:
    """Copy a donor instrument's whole INST FX block into `k`. `src` is
    {"kit": panel kit number, "inst": "LT"}, read from the survey's kit file. A donor named
    outright is taken as asked: `resolve_fx`'s limits (blank, third party, the set's own kits)
    are for picking one."""
    if not isinstance(src, dict) or set(src) != {"kit", "inst"} or src["inst"] not in TRACKS \
            or not isinstance(src["kit"], int) or not 1 <= src["kit"] <= 128:
        raise ReworkError(f"{name}/{inst}: fx_from is {{\"kit\": 1-128, \"inst\": one of {TRACKS}}}")
    f = Path(survey_dir) / f"kit_{src['kit'] - 1:03d}.bin"
    if not f.exists():
        raise ReworkError(f"{name}/{inst}: no survey read of kit {src['kit']} at {f}")
    donor = Kit.from_bytes(f.read_bytes())
    block = donor.inst_fx(src["inst"])
    k.set_inst_fx(inst, block)
    return (f"{inst} INST FX {inst_fx_name(block[0])} from kit {src['kit']} "
            f"{donor.name.strip()}/{src['inst']}")


def apply_ctrl(k: Kit, roles: dict, tones: dict, name: str = "", scheme: dict | None = None) -> list:
    """Set CTRL Sel to User and give each instrument the CTRL parameter of its role (ROLE_CTRL),
    picked by its tone's type. Returns one note per instrument."""
    scheme = scheme or ROLE_CTRL
    k.ctrl_sel = "User"
    notes = []
    for inst in TRACKS:
        tid = k.get(inst, "tone")
        ttype = (tones.get(str(tid)) or {}).get("type")
        if ttype not in ("ACB", "SAMPLE"):
            raise ReworkError(f"{name}/{inst}: tone {tid} is not in the tone list, so its CTRL cannot be chosen")
        want = scheme[roles[inst]]
        param = want[ttype] if isinstance(want, dict) else want
        try:
            k.set_ctrl(inst, ctrl_code(param, ttype, inst))
        except KitError as err:
            raise ReworkError(f"{name}: {err}") from None
        notes.append(f"{inst} CTRL {param}")
    return notes


# ------------------------------------------------------------------ the FM-1 alongside the set
#
# The spec's "fm1" block: {"measure": [{slot, inst}], "roots": {tone: measured}, "projects":
# {"A": {name, key_from, mode, seed, energy, length, parts: {"track": {shape, engine, register,
# rhythm?}}}}}, and per slot "fm1": {"project": letter, "plays": {variation: [tracks]},
# "load": letter?}. A slot names the project the FM-1 holds while it plays; "load" says the
# next one goes in during this slot, with every track muted. Parts come in and out by hand
# (mutes): `plays` is what the cue sheet tells the player, per route row.
#
# The rule the checks follow (docs/PERFORMANCE.md): one bass and one line at a time. A key comes
# only from a measured root (`tr8s roots`); nothing here guesses one.

PROJECT_LETTERS = "ABCD"
REGISTERS = {"low": "E1", "mid": "E2", "high": "E3"}   # the octave a part's root falls in, from here up
SWING_SHUFFLE = 15            # above this a straight 16th on an even step flams against the TR-8S
LINE_SHAPES = ("acid", "lead", "arp")
BASS_SHAPES = ("bass", "acid")


def register_root(pc: str, register: str) -> str:
    """The note of pitch class `pc` in a register: the first one at or above its start (E1, E2, E3)."""
    from .audio import NOTE_NAMES
    from .melody import midi_to_note, note_to_midi
    if register not in REGISTERS:
        raise ReworkError(f"register {register!r}: one of {', '.join(REGISTERS)}")
    if pc not in NOTE_NAMES:
        raise ReworkError(f"pitch class {pc!r}: one of {' '.join(NOTE_NAMES)}")
    start = note_to_midi(REGISTERS[register])
    return midi_to_note(start + (NOTE_NAMES.index(pc) - start) % 12)


def _measured(roots: dict, tone: str):
    r = roots.get(tone)
    return r if r and r.get("clear") and r.get("pc") else None


def _fm1_projects(f: dict) -> dict:
    from .lines import scale_pitches
    from .synth import minitone as mt
    from .tools._core import ToolError
    from .tools.synth import build as synth_build
    roots = f.get("roots") or {}
    out = {}
    for letter, pj in sorted((f.get("projects") or {}).items()):
        if letter not in PROJECT_LETTERS:
            raise ReworkError(f"FM-1 project {letter!r}: the FM-1 has projects A-D")
        tone = pj.get("key_from")
        r = _measured(roots, tone)
        if r is None:
            raise ReworkError(f"FM-1 project {letter}: the root of {tone!r} is not measured (or not "
                              "clearly); run `tr8s roots SPEC`. No key is guessed")
        key = f"{r['pc']} {pj.get('mode', 'minor')}"
        override = {}
        for t, part in (pj.get("parts") or {}).items():
            o = {"shape": part["shape"], "engine": part["engine"],
                 "root": register_root(r["pc"], part.get("register", "low"))}
            if part.get("rhythm") is not None:
                o["rhythm"] = part["rhythm"]
            override[str(t)] = o
        if not override:
            raise ReworkError(f"FM-1 project {letter}: no parts")
        try:
            parts = synth_build(None, key, pj.get("energy"), pj.get("seed", 0), pj.get("length", 16),
                                override)
        except (ValueError, ToolError) as e:
            raise ReworkError(f"FM-1 project {letter}: {e}") from None
        out[letter] = {"letter": letter, "index": PROJECT_LETTERS.index(letter),
                       "name": pj.get("name", letter), "key": key, "key_from": tone, "root": r,
                       "scale": scale_pitches(key)[1], "parts": parts,
                       "tracks": {t: {"shape": p.shape, "engine": p.engine, "channel": mt.CHANNELS[t],
                                      "root": p.root, "steps": p.length, "notes": p.names()}
                                  for t, p in parts.items()},
                       "warnings": [w for p in parts.values() for w in p.warnings]
                                   + _too_low(parts)}
    return out


LOWEST = "E1"                 # about 41 Hz: below this a part only muddies the kick


def _too_low(parts: dict) -> list:
    from .melody import midi_to_note, note_to_midi
    floor = note_to_midi(LOWEST)
    out = []
    for t, p in sorted(parts.items()):
        low = min((n for s in p.steps for n in s.notes), default=None)
        if low is not None and low < floor:
            out.append(f"track {t + 1} ({p.shape}) reaches {midi_to_note(low)}, below {LOWEST}: "
                       "raise its register")
    return out


def _slot_warnings(e: dict, project: dict, plays_sets: list, roots: dict) -> list:
    from .audio import NOTE_NAMES
    from .synth import minitone as mt
    out = []
    parts = project["parts"]
    playing = sorted({t for p in plays_sets for t in p})
    if not playing:
        return out
    yellow = [i for i, role in e["roles"].items() if role == "acid"]
    for t in playing:
        p = parts[t]
        label = f"FM-1 track {t + 1} ({p.shape})"
        if abs(e.get("shuffle", 0)) > SWING_SHUFFLE:       # signed: either way swings
            odd = [i + 1 for i, s in enumerate(p.steps) if s.sounding and not s.tie and i % 2]
            if odd:
                out.append(f"shuffle {e['shuffle']}: {label} has notes on swung 16ths "
                           f"(steps {', '.join(map(str, odd[:6]))}): they flam against the TR-8S")
        for inst in yellow:
            line = inst in (e.get("tune_lines") or [])
            if p.shape in BASS_SHAPES:
                out.append(f"{label} plays under the TR-8S's {inst} (yellow): two basses at once")
            elif line and p.shape in LINE_SHAPES:
                out.append(f"{label} plays over the TR-8S's {inst} line: two lines at once")
    for plays in {tuple(p) for p in plays_sets if p}:
        out += [f"tracks {', '.join(str(t + 1) for t in plays)}: {w}"
                for w in mt.voice_budget({t: parts[t] for t in plays})]
    for inst, d in (e.get("kit_design") or {}).items():
        r = _measured(roots, d.get("tone"))
        if r and NOTE_NAMES.index(r["pc"]) not in project["scale"]:
            out.append(f"{inst} ({d['tone']}) sounds {r['pc']}, outside {project['key']}: pull its "
                       "fader while the FM-1 plays")
    return out


def fm1_plan(spec: dict, entries: list) -> dict | None:
    """
    The FM-1 side of the set, resolved: each project's key (from a measured root) and parts,
    and per slot the route rows with what the FM-1 plays and what goes in and out by hand.
    Pure. None when the spec has no "fm1" block. Refuses an unmeasured root, a project nobody
    loads, a route variation without a `plays`, and a track the project does not have.
    """
    from .cuesheet import _route_rows
    f = spec.get("fm1")
    if not f:
        return None
    projects = _fm1_projects(f)
    roots = f.get("roots") or {}
    given = {s["slot"]: s.get("fm1") for s in spec["slots"]}
    slots, prev, loaded, first = [], [], None, None
    for e in entries:
        where = e["panel"]
        sf = given.get(where) or {}
        project = sf.get("project")
        if project is not None:
            if project not in projects:
                raise ReworkError(f"{where}: FM-1 project {project!r} is not in fm1.projects")
            if loaded is None:
                first = loaded = project
            elif project != loaded:
                raise ReworkError(f"{where}: plays FM-1 project {project}, but {loaded} is loaded and no "
                                  f"slot before loads {project}")
        plays_map = sf.get("plays") or {}
        variations = [r["variation"] for r in e["route"]]
        if project is not None:
            missing = [v for v in variations if v not in plays_map]
            extra = [v for v in plays_map if v not in variations]
            if missing or extra:
                raise ReworkError(f"{where}: fm1.plays needs exactly the route's variations "
                                  f"{''.join(variations)}; missing {missing}, not in the route {extra}")
        elif any(plays_map.values()):
            raise ReworkError(f"{where}: fm1.plays without a project")
        rows = []
        for bar, variation, role, n, _hits in _route_rows(e)[0]:     # the very rows the sheet prints
            plays = sorted(plays_map.get(variation) or [])
            bad = [t for t in plays if not isinstance(t, int) or t not in projects[project]["parts"]]
            if bad:
                raise ReworkError(f"{where} {variation}: FM-1 project {project} has no track {bad}")
            rows.append({"bar": bar, "variation": variation, "role": role, "bars": n,
                         "plays": plays, "in": [t for t in plays if t not in prev],
                         "out": [t for t in prev if t not in plays]})
            prev = plays
        load = sf.get("load")
        if load is not None:
            if load not in projects or load == loaded:
                raise ReworkError(f"{where}: fm1.load {load!r} is not another project of fm1.projects")
            if any(r["plays"] for r in rows):
                raise ReworkError(f"{where}: loads project {load}, so every FM-1 track is muted in it")
            if first is None:
                first = load                  # the set's first project arrives by a load mid-set
        warnings = _slot_warnings(e, projects[project], [r["plays"] for r in rows], roots) \
            if project is not None else []
        slots.append({"panel": where, "project": loaded, "rows": rows, "load": load,
                      "first_of_project": project is not None and (not slots or slots[-1]["project"] != project),
                      "warnings": warnings})
        if load is not None:
            loaded = load
    # loaded before the set only when the first slot already plays it; otherwise a slot loads it
    before = first if slots and slots[0]["project"] == first and first is not None else None
    return {"projects": projects, "slots": slots, "first": first, "before_set": before,
            "roots": roots, "measure": f.get("measure") or []}


ROOTS_AGREE = 15              # cents: two measurements of one tone further apart than this disagree


EACH_KEYS = ("pc", "note", "cents", "hz", "hits", "spread_cents", "clear", "measured")


def merge_roots(measured: list, on: str, previous: dict | None = None) -> dict:
    """
    {tone: root} from [(slot, inst, tone, measure_root result)], merged with the roots stored
    before (`previous`, as this returns them): a stored measurement of a slot and instruction
    not measured again is kept, and a new one replaces it unless the new one is not clear and
    the stored one is (a noisy re-run never loses a good root). A tone measured more than once
    must agree (one pitch class, within ROOTS_AGREE cents) or it is not clear. Pure.
    """
    by_tone: dict = {}
    for tone, root in (previous or {}).items():
        for x in root.get("each") or []:
            r = dict(x)
            r.setdefault("pc", (r.get("note") or "").rstrip("-0123456789") or None)
            by_tone.setdefault(tone, {})[(x["slot"], x["inst"])] = r
    for slot, inst, tone, r in measured:
        old = by_tone.setdefault(tone, {}).get((slot, inst))
        if old and old.get("clear") and not r.get("clear"):
            continue
        by_tone[tone][(slot, inst)] = {**r, "measured": on}
    out = {}
    for tone, each in by_tone.items():
        rows = [(s, i, r) for (s, i), r in each.items()]
        clear = [(s, i, r) for s, i, r in rows if r.get("clear")]
        how = ", ".join(f"{s} {i}" for s, i, _ in rows)
        base = {"measured": max(r.get("measured") or on for _, _, r in rows),
                "how": f"TR-8S USB audio, note-ons on {how}",
                "each": [{"slot": s, "inst": i, **{k: r.get(k) for k in EACH_KEYS}} for s, i, r in rows]}
        if not clear:
            out[tone] = {**base, "clear": False, "why": "no clear measurement"}
            continue
        pcs = {r["pc"] for _, _, r in clear}
        cents = [r["cents"] for _, _, r in clear]
        if len(pcs) > 1 or max(cents) - min(cents) > ROOTS_AGREE:
            out[tone] = {**base, "clear": False, "why": f"the measurements disagree: "
                         + ", ".join(f"{r['note']} {r['cents']:+d}" for _, _, r in clear)}
            continue
        r0 = clear[0][2]
        out[tone] = {**base, "clear": True, "pc": r0["pc"], "note": r0["note"],
                     "cents": round(sum(cents) / len(cents)), "hz": r0["hz"]}
    return out


SILENT_STEPS = 16


def all_tracks(parts: dict) -> dict:
    """`parts` plus a silent part (rests, no engine change) on every other FM-1 track. Pure."""
    from .synth import minitone as mt
    from .synth.line import Part, SynthStep
    out = dict(parts)
    key = next(iter(parts.values())).key if parts else "C minor"
    for t in range(mt.TRACKS):
        if t not in out:
            out[t] = Part("rest", key, "C2", 0, 0.0, [SynthStep() for _ in range(SILENT_STEPS)])
    return out


def fm1_push(fplan: dict, letters, save: bool = False, ask=None, log=print,
             done: list | None = None) -> list:
    """
    Write projects' parts to the FM-1: RAM only (an audition: they play now, gone at power-off),
    or with `save` then saved to their slot, which stops the FM-1's transport and overwrites the
    slot (no undo). `ask(question) -> bool` is asked before each save; a no skips that project
    and nothing of it is sent. Never opens the TR-8S.

    All six tracks are written: a track the project does not use gets a silent part (rests, 16
    steps), so nothing left in the FM-1's working memory by an earlier project is saved with
    this one. An audition (RAM only) takes one project: a second would replace the first.

    The record of each project is appended to `done` as it goes (and returned), so a caller
    that passes its own list still has it when a later project fails.
    """
    from .tools._core import fm1
    from .tools.synth import push
    letters = list(letters)
    if not save and len(letters) != 1:
        raise ReworkError(f"an audition writes one project into the FM-1's working memory, got "
                          f"{', '.join(letters) or 'none'}: name one (--project A)")
    done = [] if done is None else done
    for letter in letters:
        pj = fplan["projects"].get(letter)
        if pj is None:
            raise ReworkError(f"FM-1 project {letter!r} is not in the plan")
        if save:
            used = fm1().project_used(pj["index"])
            q = (f"FM-1 project {letter} {'holds a saved project' if used else 'is empty'}. Overwrite "
                 f"it with {pj['name']} ({pj['key']}, {len(pj['parts'])} parts)? This stops the "
                 "FM-1's transport and cannot be undone.")
            if ask is None or not ask(q):
                log(f"project {letter}: not saved, nothing sent")
                done.append({"project": letter, "sent": None, "saved": None, "skipped": True})
                continue
        try:
            r = push(all_tracks(pj["parts"]), project=pj["index"] if save else None)
        except Exception as e:
            done.append({"project": letter, "saved": None, "failed": str(e)})
            raise
        log(f"project {letter}: {r['sent']['frames']} frames sent"
            + (f", saved to slot {letter}" if r.get("saved") else " (RAM only: an audition)"))
        done.append({"project": letter, **r})
    return done

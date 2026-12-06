"""The rework: copy an onboard pattern and kit into the set's slots, rename, retempo, recolour."""

import json
from pathlib import Path

import pytest

from fake import load_fixture_kit, load_fixture_pattern, make_device
from tr8s import melody, rework
from tr8s.kit import TRACKS, Kit
from tr8s.pattern import Pattern


def _source(tempo=125.0, kit_panel=65) -> bytes:
    p = Pattern.from_bytes(load_fixture_pattern())
    for v in "ABCDEFGH":
        p.clear_variation(v)
        p.set_steps(v, "BD", "x...x...x...x...")
        p.set_steps(v, "RS", "x..x..x..x..x..x")
    p.clear_variation("E")
    p.set_steps("E", "CH", "..x...x...x...x.")            # a kickless break
    p.set_steps("G", "SD", "xxxxxxxxxxxxxxxx")             # the densest
    p.tempo = tempo
    p.kit = kit_panel - 1
    return p.to_bytes()


@pytest.fixture
def survey(tmp_path):
    src = _source()
    (tmp_path / "pattern_064.bin").write_bytes(src)                     # 5-01
    (tmp_path / "pattern_127.bin").write_bytes(load_fixture_pattern())  # 8-16, as it is
    spec = {"name": "t", "slots": [{"slot": "8-16", "source": "5-01", "bpm": 126, "label": "LAST",
                                    "role": "a copied slot"}]}
    return tmp_path, spec, src


def test_plan_resolves_slot_kit_roles_and_route(survey):
    d, spec, src = survey
    (e,) = rework.plan(spec, d)
    assert e["panel"] == "8-16" and e["kit_panel"] == 128 and e["source_kit_panel"] == 65
    assert e["name"] == "01 LAST" and e["bpm"] == 126
    assert e["roles"]["RS"] == "odd1" and e["colours"]["RS"] == rework.ROLE_COLOURS["odd1"]
    assert e["colours"]["BD"] == 0 and e["colours"]["CH"] == 6
    used = [r["variation"] for r in e["route"]]
    assert sorted(used) == list("ABCDEFGH")                   # every variation once
    assert {"variation": "E", "role": "break (no kick)"}.items() <= next(
        r for r in e["route"] if r["variation"] == "E").items()
    assert e["route"][-2]["variation"] == "G" or e["route"][-1]["variation"] == "G"


def test_route_without_a_kickless_variation_never_repeats_one():
    p = Pattern.from_bytes(_source())
    p.set_steps("E", "BD", "x...............")
    from tr8s.survey import analyse_pattern
    r = rework.route(analyse_pattern(p.to_bytes()))
    vs = [x["variation"] for x in r]
    assert sorted(vs) == list("ABCDEFGH")
    assert any(x["role"] == "break (mute the kick)" for x in r)


def test_build_copies_whole_blobs_kits_first_and_repairs_the_reference(survey):
    d, spec, src = survey
    entries = rework.plan(spec, d)
    kit = bytearray(load_fixture_kit())
    d_, t = make_device(patterns={64: src, 127: load_fixture_pattern()}, kits={64: bytes(kit)})
    done = rework.build(d_, entries, d, sleep=lambda s: None, log=lambda *a: None)
    assert done["failed"] is None
    assert done["kits"] == [128] and done["patterns"] == ["8-16"]
    # order on the wire: the owned pattern, then the kit, then the set's pattern
    kinds = [k for k, _ in t.sent]
    assert kinds.index("kit") < len(kinds) - 1 - kinds[::-1].index("pattern")
    out = Pattern.from_bytes(t.slots["pattern"][127])
    assert out.name == "01 LAST" and out.tempo == 126 and out.kit == 127
    body = lambda b: b[144:]                                   # everything after the header
    assert body(t.slots["pattern"][127]) == body(src)          # undecoded bytes come along
    k = Kit.from_bytes(t.slots["kit"][127])
    assert k.name == "01 LAST" and k.color("RS") == rework.ROLE_COLOURS["odd1"]
    assert (d / "kit_064.bin").exists()


def test_build_refuses_a_source_that_changed_since_the_survey(survey):
    d, spec, src = survey
    entries = rework.plan(spec, d)
    changed = bytearray(src)
    changed[500] ^= 1
    d_, t = make_device(patterns={64: bytes(changed), 127: load_fixture_pattern()},
                        kits={64: load_fixture_kit()})
    done = rework.build(d_, entries, d, sleep=lambda s: None, log=lambda *a: None)
    assert "changed since the survey" in done["failed"]["error"]
    assert t.sent == []


SPEC_FIXTURE = Path(__file__).parent / "fixtures" / "rework_spec.json"        # made up


def test_a_spec_file_loads():
    spec = rework.load_spec(SPEC_FIXTURE)
    assert [s["slot"] for s in spec["slots"]] == ["2-01", "2-02"]


def test_the_cue_sheet_has_setup_legend_order_and_a_page_per_pattern(survey):
    from datetime import date
    from tr8s.cuesheet import render_rework
    d, spec, src = survey
    entries = rework.plan(spec, d)
    md = render_rework(spec, entries, date(2026, 11, 13))
    for part in ("## One-time setup on the panel", "KitSel = PTN", "## Fader colours",
                 "| yellow | acid voice |", "## Running order", "## 1. 01 LAST · pad 8-16 · kit 128",
                 "### Route through A-H", "Last pattern."):
        assert part in md, part
    assert "Odd-cycle voices (green faders): RS" in md
    assert "CTRL" not in md.split("## Fader colours")[0]


def test_the_cue_sheet_names_the_kits_ctrl_map_when_the_spec_writes_one(survey):
    from datetime import date
    from tr8s.cuesheet import render_rework
    d, spec, src = survey
    entries = rework.plan(spec, d)
    setup = render_rework(dict(spec, ctrl=True), entries, date(2026, 11, 25)).split("## Fader colours")[0]
    assert "CTRL knobs: already set in each kit" in setup
    assert "**snares, rims, cymbals and effects = reverb send**" in setup
    assert "**closed hats and open hats = delay send**" in setup
    assert "WRITE → System" not in setup.split("CTRL knobs")[1].split("\n")[0]


def test_a_big_tempo_change_is_hidden_in_a_bridge():
    from tr8s.cuesheet import _transition
    a = {"bpm": 140, "panel": "8-08", "name": "08 SLOW"}
    b = {"bpm": 172, "panel": "8-09", "name": "09 FAST"}
    assert "hidden in a bridge" in " ".join(_transition(a, b))
    assert "Keep the kick running" in " ".join(_transition(a, dict(b, bpm=142)))


def test_coarse_lines_become_fine_tune_folded_into_the_window():
    p = Pattern.from_bytes(load_fixture_pattern())
    for blk in range(10):
        p.clear_motion(blk, "MT")
    p.set_motion("A", "MT", 0, ctrl=24 + 5)      # +5: fits
    p.set_motion("A", "MT", 1, ctrl=24 + 8)      # +8: folded to -4
    p.set_motion("A", "MT", 2, ctrl=24 - 3)      # -3
    r = rework.coarse_to_fine(p, ["MT"])
    assert r == {"moved": 3, "folded": 1, "clamped": 0}
    got = [p.get_motion("A", "MT", s) for s in range(3)]
    assert [g["tune"] for g in got] == [122, -97, -73]
    assert all(g["ctrl"] is None for g in got)


def test_clear_ctrl_keeps_fine_tune():
    p = Pattern.from_bytes(load_fixture_pattern())
    p.set_motion("B", "LT", 4, tune=50, ctrl=200)
    assert rework.clear_ctrl(p, ["LT"]) >= 1
    m = p.get_motion("B", "LT", 4)
    assert m["tune"] == 50 and m["ctrl"] is None


def test_a_kit_is_designed_from_the_blank_kit_and_a_sample_donor():
    from tr8s.kit import SAMPLE_PARAM_OFFSETS
    base = Kit.from_bytes(load_fixture_kit())
    donor = Kit.from_bytes(load_fixture_kit())
    o = donor.record_offset("LT")
    for off in SAMPLE_PARAM_OFFSETS:
        donor.raw[o + off] = 99
    tones = {"0": {"name": "909 Bass1", "type": "ACB"}, "300": {"name": "Test Bass", "type": "SAMPLE"}}
    colours = {i: 0 for i in TRACKS}
    colours["MT"] = 2
    k, notes = rework.design_kit(base, {"*": (donor, "LT")},
                                 {"BD": {"tone": "909 Bass1", "decay": 110},
                                  "MT": {"tone": "Test Bass", "decay": 100, "reverb": 30}},
                                 tones, "01 TEST", colours)
    assert k.name == "01 TEST"
    assert k.get("BD", "tone") == 0 and k.get("BD", "decay") == 110
    assert k.get("MT", "tone") == 300 and k.has_sample_params("MT") and k.get("MT", "reverb") == 30
    assert k.color("MT") == 2 and any("sample record" in n for n in notes)
    # LFO depth 0 is "no LFO", stored as 0x80 like the blank kit; raw 0 would be depth -128
    assert all(k.raw[k.record_offset(i) + 11] == 0x80 for i in ("BD", "MT"))
    with pytest.raises(rework.ReworkError, match="no tone named"):
        rework.design_kit(base, {}, {"BD": {"tone": "Nope"}}, tones, "x", colours)


def test_a_second_build_skips_what_is_already_in_place(survey):
    d, spec, src = survey
    entries = rework.plan(spec, d)
    d_, t = make_device(patterns={64: src, 127: load_fixture_pattern()}, kits={64: load_fixture_kit()})
    first = rework.build(d_, entries, d, sleep=lambda s: None, log=lambda *a: None)
    assert first["failed"] is None and first["patterns"] == ["8-16"]
    t.sent.clear()
    again = rework.build(d_, rework.plan(spec, d), d, sleep=lambda s: None, log=lambda *a: None)
    assert again["failed"] is None and again["kits"] == [] and again["patterns"] == []
    assert again["skipped"] == ["kit 128", "pattern 8-16"]
    assert t.sent == [("pattern", 127)]            # only the owned-pattern step writes


def test_soften_scales_drum_pitch_clears_decay_and_keeps_lines():
    p = Pattern.from_bytes(load_fixture_pattern())
    for blk in range(10):
        for inst in ("SD", "MT"):
            p.clear_motion(blk, inst)
    p.set_motion("A", "SD", 0, tune=100)
    p.set_motion("A", "SD", 1, tune=1)                 # rounds to 0: removed
    o = p._motion_offset(0, "SD", 2)
    p.raw[o + 1], p.raw[o + 3] = 200, 0x40              # a decay-lane step
    p.set_motion("A", "MT", 0, tune=100)                # the melodic voice
    r = rework.soften(p, keep=["MT"], scale=0.25)
    assert p.get_motion("A", "SD", 0)["tune"] == 25
    assert p.get_motion("A", "SD", 1)["mask"] == 0
    assert p.get_motion("A", "SD", 2)["mask"] == 0
    assert p.get_motion("A", "MT", 0)["tune"] == 100
    assert r["scaled"] >= 1 and r["cleared"] >= 1 and r["decay_cleared"] >= 1


def test_only_touches_the_named_slots(survey):
    d, spec, src = survey
    entries = rework.plan(spec, d)
    d_, t = make_device(patterns={64: src, 127: load_fixture_pattern()}, kits={64: load_fixture_kit()})
    with pytest.raises(rework.ReworkError, match="none of"):
        rework.build(d_, entries, d, sleep=lambda s: None, log=lambda *a: None, only=["8-01"])
    assert t.sent == []
    done = rework.build(d_, entries, d, sleep=lambda s: None, log=lambda *a: None, only=["8-16"])
    assert done["failed"] is None and done["patterns"] == ["8-16"]


# ------------------------------------------------------------------ the FM-1 alongside the set

def _fm1_spec(spec, entries, roots=True, plays=None):
    route = [r["variation"] for r in entries[0]["route"]]
    s = json.loads(json.dumps(spec))
    s["fm1"] = {"roots": {"Test Bass": {"pc": "E", "note": "E1", "cents": 3, "clear": True}} if roots else {},
                "projects": {"A": {"name": "ONE", "key_from": "Test Bass", "mode": "minor", "seed": 1,
                                   "parts": {"1": {"shape": "bass", "engine": "ANALOG4", "register": "low",
                                                   "rhythm": [5, 0]},
                                             "2": {"shape": "stab", "engine": "FMTONE", "register": "mid"}}}}}
    s["slots"][0]["fm1"] = {"project": "A",
                            "plays": plays if plays is not None else
                            {v: ([1] if n == 1 else [1, 2] if n > 1 else []) for n, v in enumerate(route)}}
    return s


def test_fm1_plan_needs_a_measured_root(survey):
    d, spec, _ = survey
    entries = rework.plan(spec, d)
    with pytest.raises(rework.ReworkError, match="not measured"):
        rework.fm1_plan(_fm1_spec(spec, entries, roots=False), entries)


def test_fm1_plan_needs_every_route_variation_and_known_tracks(survey):
    d, spec, _ = survey
    entries = rework.plan(spec, d)
    with pytest.raises(rework.ReworkError, match="exactly the route's variations"):
        rework.fm1_plan(_fm1_spec(spec, entries, plays={"A": [1]}), entries)
    route = [r["variation"] for r in entries[0]["route"]]
    with pytest.raises(rework.ReworkError, match="no track"):
        rework.fm1_plan(_fm1_spec(spec, entries, plays={v: [5] for v in route}), entries)


def test_fm1_plan_keys_parts_and_hand_cues(survey):
    d, spec, _ = survey
    entries = rework.plan(spec, d)
    fp = rework.fm1_plan(_fm1_spec(spec, entries), entries)
    a = fp["projects"]["A"]
    assert a["key"] == "E minor" and a["tracks"][1]["root"] == "E1" and a["tracks"][2]["root"] == "E2"
    rows = fp["slots"][0]["rows"]
    assert rows[0]["plays"] == [] and rows[1]["in"] == [1] and rows[2]["in"] == [2]
    assert fp["slots"][0]["first_of_project"] and fp["first"] == "A"


def test_the_cue_sheet_carries_the_fm1(survey):
    from datetime import date
    from tr8s.cuesheet import render_rework
    d, spec, _ = survey
    entries = rework.plan(spec, d)
    s = _fm1_spec(spec, entries)
    md = render_rework(s, entries, date(2026, 11, 13), rework.fm1_plan(s, entries))
    for part in ("| FM-1 | Key |", "A: bass, stab", "## Before the set", "load project A, mute every track",
                 "| FM-1 plays | By hand on the FM-1 |", "unmute track 2", "unmute track 3",
                 "**Project A · ONE · E minor**", "CLK) **TRS**"):
        assert part in md, part
    quiet = _fm1_spec(spec, entries, plays={r["variation"]: [] for r in entries[0]["route"]})
    md = render_rework(quiet, entries, date(2026, 11, 13), rework.fm1_plan(quiet, entries))
    assert "every FM-1 track stays muted: the TR-8S alone" in md and "A, all muted" in md


def test_a_project_nobody_loads_is_refused(survey):
    d, spec, _ = survey
    entries = rework.plan(spec, d)
    s = _fm1_spec(spec, entries)
    s["fm1"]["projects"]["B"] = s["fm1"]["projects"]["A"]
    s["slots"][0]["fm1"]["project"] = "B"
    s["slots"].insert(0, {**s["slots"][0], "slot": "8-15", "fm1": {"project": "A", "plays": {}}})
    # only the ordering matters here: B after A with no load in between
    entries2 = [dict(entries[0], panel="8-15", route=[]), entries[0]]
    with pytest.raises(rework.ReworkError, match="no slot before loads B"):
        rework.fm1_plan(s, entries2)


def test_register_root_and_merge_roots():
    assert rework.register_root("A", "low") == "A1"
    assert rework.register_root("E", "low") == "E1" and rework.register_root("D#", "low") == "D#2"
    assert rework.register_root("C", "high") == "C4"
    one = {"clear": True, "pc": "A", "note": "A1", "cents": -10, "hz": 54.7, "hits": 4, "spread_cents": 2}
    two = dict(one, cents=-4)
    r = rework.merge_roots([("8-01", "MT", "Test Bass", one), ("8-04", "HT", "Test Bass", two)], "d")
    assert r["Test Bass"]["clear"] and r["Test Bass"]["cents"] == -7
    r = rework.merge_roots([("8-01", "MT", "X", one), ("8-04", "HT", "X", dict(one, pc="A#", note="A#1"))], "d")
    assert not r["X"]["clear"] and "disagree" in r["X"]["why"]
    r = rework.merge_roots([("8-01", "MT", "Y", {"clear": False, "hits": 1})], "d")
    assert not r["Y"]["clear"]


def test_sweeps_are_told_apart_from_semitone_lines():
    assert rework.is_sweep([-3.25, 0.29, 2.72])
    assert not rework.is_sweep([-5.0, 0.0, 1.01, 3.0])
    assert not rework.is_sweep([])


def test_a_push_writes_all_six_tracks_and_an_audition_takes_one_project(survey):
    from tr8s.synth import minitone as mt
    d, spec, _ = survey
    entries = rework.plan(spec, d)
    fp = rework.fm1_plan(_fm1_spec(spec, entries), entries)
    full = rework.all_tracks(fp["projects"]["A"]["parts"])
    assert sorted(full) == list(range(mt.TRACKS))
    assert all(not s.sounding for t in (0, 3, 4, 5) for s in full[t].steps) and full[1].steps[0].sounding
    frames = mt.setup_frames(full) + mt.to_syx(full)
    assert {f[5] for f in frames if f[4] == mt.CMDS["TRACK_STEP"]} == set(range(mt.TRACKS))
    fp["projects"]["B"] = fp["projects"]["A"]
    with pytest.raises(rework.ReworkError, match="one project"):
        rework.fm1_push(fp, ["A", "B"])                       # refused before any port is opened


def test_a_first_project_loaded_mid_set_renders(survey):
    from datetime import date
    from tr8s.cuesheet import render_rework
    d, spec, _ = survey
    (e,) = rework.plan(spec, d)
    s = _fm1_spec(spec, [e])
    s["slots"].insert(0, {**s["slots"][0], "slot": "8-15", "fm1": {"load": "A"}})
    entries = [dict(e, panel="8-15", index=1, route=[]), dict(e, index=2)]
    fp = rework.fm1_plan(s, entries)
    assert fp["first"] == "A" and fp["before_set"] is None
    assert fp["slots"][0]["load"] == "A" and fp["slots"][1]["first_of_project"]
    md = render_rework(s, entries, date(2026, 11, 14), fp)
    assert "**Load project A during this pattern**" in md and "No project is loaded yet" in md
    assert "The first project is loaded during the set" in md


def test_negative_shuffle_swings_too():
    from tr8s.synth.line import Part, SynthStep
    steps = [SynthStep(notes=(45,)) if i % 2 else SynthStep() for i in range(16)]
    project = {"parts": {2: Part("stab", "A minor", "A2", 0, 0.5, steps)}, "scale": [9, 11, 0, 2, 4, 5, 7],
               "key": "A minor"}
    e = {"roles": {}, "shuffle": -40}
    assert any("swung 16ths" in w for w in rework._slot_warnings(e, project, [[2]], {}))
    e["shuffle"] = 10
    assert not any("swung 16ths" in w for w in rework._slot_warnings(e, project, [[2]], {}))


def test_a_rerun_keeps_the_roots_it_did_not_measure_and_never_loses_a_good_one():
    good = {"clear": True, "pc": "A", "note": "A1", "cents": -10, "hz": 54.7, "hits": 4, "spread_cents": 2}
    first = rework.merge_roots([("8-01", "MT", "Test Bass", good),
                                ("8-04", "HT", "Test Bass", dict(good, cents=-6))], "d1")
    noisy = {"clear": False, "hits": 1}
    again = rework.merge_roots([("8-04", "HT", "Test Bass", noisy)], "d2", previous=first)
    r = again["Test Bass"]
    assert r["clear"] and r["cents"] == -8 and len(r["each"]) == 2
    better = rework.merge_roots([("8-04", "HT", "Test Bass", dict(good, cents=-12))], "d2", previous=first)
    assert better["Test Bass"]["cents"] == -11 and better["Test Bass"]["measured"] == "d2"


def test_kits_only_writes_the_kit_and_no_pattern_content(survey):
    d, spec, src = survey
    (d / "tones.json").write_text(json.dumps({"0": {"name": "909 Bass1", "type": "ACB"}}))
    base = Kit.from_bytes(load_fixture_kit())
    base.name = "DEFAULT"
    (d / "kit_112.bin").write_bytes(base.to_bytes())
    spec = json.loads(json.dumps(spec))
    spec["base_kit"] = 113
    spec["slots"][0]["kit"] = {"BD": {"tone": "909 Bass1"}}
    entries = rework.plan(spec, d)
    designed = rework.design_kits(spec, entries, d)
    edited = load_fixture_pattern()                           # the player's own 8-16, edited
    d_, t = make_device(patterns={64: src, 127: edited}, kits={127: load_fixture_kit()})
    done = rework.build(d_, entries, d, designed=designed, sleep=lambda s: None,
                        log=lambda *a: None, kits_only=True)
    assert done["failed"] is None and done["kits"] == [128] and done["patterns"] == []
    assert t.slots["pattern"][127] == edited                  # only rewritten from its own read
    assert {i for k, i in t.sent if k == "pattern"} == {127}       # own step + kit-reference repair
    assert any("--kits-only" in w for w in rework.writes(entries, kits_only=True))



def test_master_probability_is_101_plus_the_value_and_0_when_never_set():
    p = Pattern.from_bytes(load_fixture_pattern())
    p.raw[115] = 0
    assert p.master_prob == 0
    p.master_prob = 51
    assert p.raw[115] == 152 and p.master_prob == 51
    p.master_prob = -100
    assert p.raw[115] == 1
    with pytest.raises(Exception, match="-100..100"):
        p.master_prob = 101


def test_the_spec_refuses_a_master_probability_out_of_range(tmp_path):
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"slots": [{"slot": "8-01", "source": "5-01", "bpm": 128, "label": "X",
                                        "master_prob": 150}]}))
    with pytest.raises(rework.ReworkError, match="master_prob"):
        rework.load_spec(f)


def test_patch_kit_changes_only_what_the_spec_names():
    current = Kit.from_bytes(load_fixture_kit())
    o_oh, o_rs, o_bd = (Kit.record_offset(i) for i in ("OH", "RS", "BD"))
    current.raw[o_oh + 5] = 75                                   # set by the machine or the panel
    current.set("BD", "lfo", 20)                                  # a panel tweak the spec does not name
    current.raw[o_rs + 4] = 99                                    # the RS fader
    designed = current.copy()
    designed.name = "NEW"
    designed.raw[o_oh + 5] = 104
    designed.set("BD", "lfo", 0)
    designed.set("BD", "decay", (current.get("BD", "decay") + 10) % 256)
    designed.set("RS", "tone", (current.get("RS", "tone") + 1) % 600)
    designed.raw[o_rs + 7] = 33                                   # part of the new record
    designed.set_color("RS", 9)
    k, what = rework.patch_kit(current, designed, {"BD": {"tone": "x"}, "RS": {"tone": "y"}})
    assert k.name == "NEW" and k.color("RS") == 9
    assert k.raw[o_oh + 5] == 75                                  # OH is not in the spec: kept
    assert k.get("BD", "lfo") == 20 and k.get("BD", "decay") == designed.get("BD", "decay")
    assert k.get("RS", "tone") == designed.get("RS", "tone") and k.raw[o_rs + 7] == 33
    assert k.raw[o_rs + 4] == 99                                  # the fader level is the machine's
    assert what == ["BD decay", "RS tone"]


def test_steps_only_sets_probability_on_the_machines_pattern_and_reads_no_source(survey):
    d, spec, src = survey
    spec = json.loads(json.dumps(spec))
    spec["slots"][0]["steps"] = [{"vars": "A", "inst": "RS", "steps": [4, 5], "prob": 60}]
    spec["slots"][0]["master_prob"] = 51
    entries = rework.plan(spec, d)
    mine = Pattern.from_bytes(src)
    mine.set_steps("A", "RS", "x..x............")               # edited on the panel: no hit on 5
    d_, t = make_device(patterns={127: mine.to_bytes()}, kits={})  # the source 5-01 is not there
    done = rework.build(d_, entries, d, sleep=lambda s: None, log=lambda *a: None, steps_only=True)
    assert done["failed"] is None and done["patterns"] == ["8-16"] and done["kits"] == []
    assert done["steps_skipped"] == {"8-16": ["A RS 5"]}
    back = Pattern.from_bytes(t.slots["pattern"][127])
    assert back.get_step("A", "RS", 3)["prob"] == 60 and back.master_prob == 51
    assert back.get_steps("A", "RS") == mine.get_steps("A", "RS")   # nothing rebuilt
    again = rework.build(d_, entries, d, sleep=lambda s: None, log=lambda *a: None, steps_only=True)
    assert again["patterns"] == [] and again["skipped"] == ["pattern 8-16"]


def test_ctrl_map_by_role_and_tone_type():
    from tr8s.kit import CTRL_BASE, CTRL_SEL
    k = Kit.from_bytes(load_fixture_kit())
    k.raw[CTRL_SEL:CTRL_BASE + 11] = bytes(12)                    # the blank kit: OFF, all "---"
    ids = {"BD": 0, "MT": 300, "CH": 1, "LT": 2, "HT": 301}
    for inst, tid in ids.items():
        k.set(inst, "tone", tid)
    tones = {"0": {"type": "ACB"}, "1": {"type": "ACB"}, "2": {"type": "ACB"},
             "300": {"type": "SAMPLE"}, "301": {"type": "SAMPLE"}}
    for inst in TRACKS:
        if inst not in ids:
            k.set(inst, "tone", 1)
    roles = {**rework.DEFAULT_ROLE, "MT": "acid"}
    notes = rework.apply_ctrl(k, roles, tones, "T")
    assert k.ctrl_sel == 6                                        # User
    assert k.ctrl("BD") == 6                                      # ACB kick: Attack, read on the panel
    assert k.ctrl("MT") == 18                                     # sample acid: Filter Cutoff
    assert k.ctrl("CH") == 3 and k.ctrl("OH") == 3                # hats: Delay Send
    assert k.ctrl("SD") == 2 and k.ctrl("CC") == 2                # Reverb Send
    assert k.ctrl("LT") == 3 and k.ctrl("HT") == 18               # a light voice: delay on ACB, filter on a sample
    assert "MT CTRL FltCutoff" in notes
    k.set("BD", "tone", 300)
    rework.apply_ctrl(k, roles, tones, "T")
    assert k.ctrl("BD") == 18                                     # a sample kick gets the filter
    with pytest.raises(rework.ReworkError, match="not available"):
        rework.apply_ctrl(k, {**roles, "SD": "acid"}, tones, "T",
                          scheme={**rework.ROLE_CTRL, "acid": "FltCutoff"})   # SD is ACB here


def test_patch_kit_copies_the_ctrl_map_only_when_asked():
    from tr8s.kit import CTRL_BASE, CTRL_SEL
    current = Kit.from_bytes(load_fixture_kit())
    current.raw[CTRL_SEL:CTRL_BASE + 11] = bytes(12)
    designed = current.copy()
    designed.ctrl_sel = "User"
    designed.set_ctrl("MT", 18)
    k, what = rework.patch_kit(current, designed, {})
    assert k.ctrl_sel == 0 and k.ctrl("MT") == 0 and what == []
    k, what = rework.patch_kit(current, designed, {}, ctrl=True)
    assert k.ctrl_sel == 6 and k.ctrl("MT") == 18 and what == ["CTRL map"]


def test_fx_from_copies_a_donor_inst_fx_block_and_patch_kit_carries_only_named_ones(tmp_path):
    donor = Kit.from_bytes(load_fixture_kit())
    block = bytes([10, 0, 0, 0, 0, 128, 128, 40, 8, 47, 3]) + bytes(21)   # type 10 DRIVE
    donor.set_inst_fx("LT", block)
    donor.name = "EXPCID"
    (tmp_path / "kit_076.bin").write_bytes(donor.to_bytes())           # panel kit 77
    current = Kit.from_bytes(load_fixture_kit())
    current.set_inst_fx("CH", bytes([1]) + bytes(31))                   # an HPF set on the panel
    designed = current.copy()
    designed.set_inst_fx("CH", bytes(32))
    note = rework.apply_fx_from(designed, "HT", {"kit": 77, "inst": "LT"}, tmp_path, "T")
    assert designed.inst_fx("HT") == block and note == "HT INST FX DRIVE from kit 77 EXPCID/LT"
    k, what = rework.patch_kit(current, designed, {"HT": {"tone": "x", "fx_from": {"kit": 77, "inst": "LT"}},
                                                   "CH": {"tone": "y"}})
    assert k.inst_fx("HT") == block and "HT INST FX" in what
    assert k.inst_fx("CH")[0] == 1                                      # not named: the panel's stays
    with pytest.raises(rework.ReworkError, match="fx_from"):
        rework.apply_fx_from(designed, "HT", {"kit": 77}, tmp_path, "T")
    with pytest.raises(rework.ReworkError, match="no survey read"):
        rework.apply_fx_from(designed, "HT", {"kit": 5, "inst": "LT"}, tmp_path, "T")


def test_plain_kit_copies_need_no_tone_list(survey):
    d, spec, _ = survey
    assert rework.design_kits(spec, rework.plan(spec, d), d) == {}


def test_a_kit_design_without_a_tone_list_says_so(survey):
    d, spec, _ = survey
    spec = json.loads(json.dumps(spec))
    spec["base_kit"] = 113
    spec["slots"][0]["kit"] = {"BD": {"tone": "909 Bass1"}}
    with pytest.raises(rework.ReworkError, match="no tone list"):
        rework.design_kits(spec, rework.plan(spec, d), d)


def test_an_unreadable_designed_kit_stops_the_build_and_writes_no_kit(survey):
    d, spec, src = survey
    (d / "tones.json").write_text(json.dumps({"0": {"name": "909 Bass1", "type": "ACB"}}))
    base = Kit.from_bytes(load_fixture_kit())
    base.name = "DEFAULT"
    (d / "kit_112.bin").write_bytes(base.to_bytes())
    spec = json.loads(json.dumps(spec))
    spec["base_kit"] = 113
    spec["slots"][0]["kit"] = {"BD": {"tone": "909 Bass1"}}
    entries = rework.plan(spec, d)
    designed = rework.design_kits(spec, entries, d)
    d_, t = make_device(patterns={64: src, 127: load_fixture_pattern()}, kits={})   # kit 128: no reply
    done = rework.build(d_, entries, d, designed=designed, sleep=lambda s: None,
                        log=lambda *a: None, kits_only=True)
    assert done["failed"]["stage"] == "read kit" and done["kits"] == []
    assert not [k for k, _ in t.sent if k == "kit"]


def test_a_failing_fm1_push_keeps_the_record_of_the_projects_before(survey, monkeypatch):
    from tr8s.synth.port import Fm1Error
    d, spec, _ = survey
    entries = rework.plan(spec, d)
    fp = rework.fm1_plan(_fm1_spec(spec, entries), entries)
    fp["projects"]["B"] = dict(fp["projects"]["A"], index=1)
    calls = []

    def push(parts, project=None):
        calls.append(project)
        if len(calls) == 2:
            raise Fm1Error("no reply")
        return {"sent": {"frames": 1}, "saved": {"project": project}}

    class Box:
        def project_used(self, i):
            return False
    monkeypatch.setattr("tr8s.tools.synth.push", push)
    monkeypatch.setattr("tr8s.tools._core.fm1", lambda: Box())
    done = []
    with pytest.raises(Fm1Error):
        rework.fm1_push(fp, ["A", "B"], save=True, ask=lambda q: True, done=done, log=lambda m: None)
    assert done[0]["project"] == "A" and done[0]["saved"] and done[1]["failed"] == "no reply"


def test_rework_fm1_runs_beside_the_studio(survey, monkeypatch, capsys):
    from tr8s import cli
    d, spec, _ = survey
    monkeypatch.setattr(cli, "studio_running", lambda pidfile=None: 4242)
    spec_file = d / "spec.json"
    spec_file.write_text(json.dumps(dict(spec, survey=str(d))))
    assert cli.main(["rework", str(spec_file), "--fm1"]) == 1
    err = capsys.readouterr().err
    assert "studio server is running" not in err and "no fm1 block" in err


# ------------------------------------------------------------------ from-scratch slots

BEAT = {"A": {"BD": "x...............", "CH": "x.x.x.x.x.x.x.x."},
        "B": {"BD": "x.....x...x.....", "SD": "....x.......x...", "CH": "xoxoxoxoxoxoxoxo"},
        "C": {"SD": "....x.......x...", "CH": "x.x.x.x.x.x.x.x."}}
LINE = {"inst": "MT", "notes": {"BC": "F1 . . . F1 . . . . G#1 . . . . C1 ."}}
LINE_SEMIS = {0: 0, 4: 0, 9: 3, 14: -5}                  # 0-based step: semitones from F1


def _empty_donor() -> bytes:
    p = Pattern.from_bytes(load_fixture_pattern())
    for blk in range(10):
        p.clear_variation(blk)
    return p.to_bytes()


@pytest.fixture
def scratch(tmp_path):
    donor = _empty_donor()
    (tmp_path / "pattern_046.bin").write_bytes(donor)                   # 3-15
    spec = {"name": "t", "slots": [{"slot": "2-08", "source": "3-15", "bpm": 124, "label": "SCRATCH",
                                    "acid": "MT", "soften": 0.5, "beat": json.loads(json.dumps(BEAT))}]}
    return tmp_path, spec, donor


def _with_line(spec, root="F1", clear=True, line=LINE) -> dict:
    s = json.loads(json.dumps(spec))
    s["slots"][0]["kit"] = {"MT": {"tone": "Test Bass"}}
    s["slots"][0]["line"] = json.loads(json.dumps(line))
    s["fm1"] = {"roots": {"Test Bass": {"pc": root[:-1], "note": root, "cents": 0,
                                          "clear": clear}} if root else {}}
    return s


def _scratch_device(donor):
    kit = Pattern.from_bytes(donor).kit
    return make_device(patterns={46: donor, 23: load_fixture_pattern()},
                       kits={kit: load_fixture_kit(), 23: load_fixture_kit()})


def _build(dev, entries, d, **kw):
    return rework.build(dev, entries, d, sleep=lambda s: None, log=lambda *a: None, **kw)


def test_a_beat_is_planned_from_the_built_pattern_and_written_on_the_empty_donor(scratch):
    d, spec, donor = scratch
    (e,) = rework.plan(spec, d)
    assert e["from_scratch"] and e["beat"] == BEAT and e["line"] is None and "line_blocked" not in e
    assert e["roles"] == {**rework.DEFAULT_ROLE, "MT": "acid"}
    assert [(r["variation"], r["role"], r["hits"]) for r in e["route"]] == \
        [("A", "intro", 9), ("C", "break (no kick)", 10), ("B", "drop", 21)]
    assert e["blocks"] == ["A", "B", "C"] and e["sounding"] == ["BD", "SD", "CH"]
    assert e["step_extras"] == [] and e["tune_lines"] == []
    assert rework.made_from(e) == "written from scratch on the empty 3-15"
    pattern_line = rework.writes([e])[-1]
    assert "written from scratch on the empty 3-15" in pattern_line and "hits in A B C" in pattern_line
    assert "copy of" not in pattern_line

    dev, t = _scratch_device(donor)
    done = _build(dev, [e], d)
    assert done["failed"] is None and done["patterns"] == ["2-08"]
    got = t.slots["pattern"][23]
    out = Pattern.from_bytes(got)
    assert (out.name, out.tempo, out.kit) == ("01 SCRATCH", 124, 23)
    for blk in range(10):                                       # both fill-ins stay empty
        for inst in TRACKS:
            want = BEAT.get("ABCDEFGH"[blk] if blk < 8 else "", {}).get(inst, "." * 16)
            assert out.get_steps(blk, inst) == want, (blk, inst)
    header = set(range(0, 19))                                  # name, tempo, kit
    velocities = {Pattern._inst_offset("ABC".index(v), inst, n)
                  for v, tracks in BEAT.items() for inst, s in tracks.items()
                  for n, ch in enumerate(s) if ch != "."}
    changed = {i for i, (a, b) in enumerate(zip(donor, got)) if a != b}
    assert velocities <= changed <= velocities | header


def test_a_copied_slot_still_says_what_it_copies(survey):
    d, spec, _ = survey
    (e,) = rework.plan(spec, d)
    assert rework.made_from(e) == f"copy of 5-01 {e['source_name']!r}"
    assert rework.made_from(e) in rework.writes([e])[-1]
    assert "from_scratch" not in e and "beat" not in e


@pytest.mark.parametrize("blk, kind", [(0, "hit"), (7, "hit"), (8, "hit"), (9, "hit"),
                                       (2, "tune"), (9, "ctrl")])
def test_a_beat_needs_a_donor_that_is_empty_in_all_ten_blocks(scratch, blk, kind):
    d, spec, donor = scratch
    p = Pattern.from_bytes(donor)
    if kind == "hit":
        p.set_steps(blk, "RS", "....x...........")
    else:
        p.set_motion(blk, "RS", 4, **{kind: 20})
    (d / "pattern_046.bin").write_bytes(p.to_bytes())
    with pytest.raises(rework.ReworkError, match="is not empty"):
        rework.plan(spec, d)


@pytest.mark.parametrize("change, shown", [({"scale": "16T"}, "scale 16T and shuffle 0"),
                                            ({"scale": "32"}, "scale 32 and shuffle 0"),
                                            ({"shuffle": 12}, "scale 16 and shuffle 12"),
                                            ({"shuffle": -5}, "scale 16 and shuffle -5")])
def test_a_beat_needs_a_donor_in_straight_16ths(scratch, change, shown):
    d, spec, donor = scratch
    p = Pattern.from_bytes(donor)
    for k, v in change.items():
        setattr(p, k, v)
    (d / "pattern_046.bin").write_bytes(p.to_bytes())
    with pytest.raises(rework.ReworkError, match=shown):
        rework.plan(spec, d)
    p.scale, p.shuffle = "16", 0
    (d / "pattern_046.bin").write_bytes(p.to_bytes())
    (e,) = rework.plan(spec, d)                                # straight 16ths: fine
    assert e["shuffle"] == 0


def test_an_empty_source_without_a_beat_is_still_refused(scratch):
    d, spec, _ = scratch
    del spec["slots"][0]["beat"]
    with pytest.raises(rework.ReworkError, match="source 3-15 is empty"):
        rework.plan(spec, d)


def _load(tmp_path, slot):
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"slots": [slot]}))
    return rework.load_spec(f)


SLOT = {"slot": "2-08", "source": "3-15", "bpm": 124, "label": "X", "acid": "MT"}
HIT = "x..............."
NOTES = "F1 . . . . . . . . . . . . . . ."


@pytest.mark.parametrize("beat, why", [
    ([HIT], "must be an object"),
    ({"A": HIT}, "instrument: steps"),
    ({"I": {"BD": HIT}}, "letters from"),
    ({"a": {"BD": HIT}}, "letters from"),
    ({"": {"BD": HIT}}, "letters from"),
    ({"A": {"KICK": HIT}}, "not one of"),
    ({"A": {"BD": HIT[:-1]}}, "exactly 16"),
    ({"A": {"BD": HIT + "."}}, "exactly 16"),
    ({"A": {"BD": "X" + HIT[1:]}}, "exactly 16"),
    ({"A": {"BD": "x-.............."}}, "exactly 16"),
    ({"A": {"BD": list(HIT)}}, "exactly 16"),
    ({"AB": {"BD": HIT}, "B": {"BD": HIT}}, "BD in variation B is given twice"),
    ({"AA": {"BD": HIT}}, "given twice"),
    ({"A": {"BD": "." * 16}}, "no hit"),
    ({}, "no hit"),
])
def test_the_spec_refuses_a_bad_beat(tmp_path, beat, why):
    with pytest.raises(rework.ReworkError, match=why):
        _load(tmp_path, {**SLOT, "beat": beat})


@pytest.mark.parametrize("change, why", [
    ({"beat": None}, "needs a beat"),
    ({"acid": "LT"}, "acid voice"),
    ({"acid": None}, "acid voice"),
    ({"line": "F1"}, "must be an object"),
    ({"line": {"inst": "MT", "notes": {"B": NOTES}, "root": "F1"}}, "unknown keys"),
    ({"line": {"inst": "MT"}}, "notes must be"),
    ({"line": {"inst": "MT", "notes": {"I": NOTES}}}, "letters from"),
    ({"line": {"inst": "MT", "notes": {"B": "F1 . ."}}}, "exactly 16"),
    ({"line": {"inst": "MT", "notes": {"B": NOTES.replace("F1", "H1")}}}, "bad note"),
    ({"line": {"inst": "MT", "notes": {"BC": NOTES, "C": NOTES}}}, "variation C is given twice"),
    ({"line": {"inst": "MT", "notes": {"AB": NOTES}}}, "beat gives MT steps in variation A"),
] + [({"line": {"inst": "MT", "notes": {"B": NOTES}, "velocity": v}},
      "velocity is 100 or 55; for an exact velocity, use a `steps` entry")
     for v in (0, 1, 54, 56, 80, 90, 99, 101, 112, 100.0, "100", True)])
def test_the_spec_refuses_a_bad_line(tmp_path, change, why):
    good = {**SLOT, "beat": {"A": {"MT": HIT}, "B": {"BD": HIT}},     # MT in A, which no line names
            "line": {"inst": "MT", "notes": {"B": NOTES}, "velocity": 100}}
    assert _load(tmp_path, good)
    assert _load(tmp_path, {**good, "line": {**good["line"], "velocity": 55}})
    with pytest.raises(rework.ReworkError, match=why):
        _load(tmp_path, {**good, **change})


def test_a_lead_out_closes_the_route_and_an_intro_opens_it_even_without_a_kick(scratch):
    d, spec, _ = scratch
    spec["slots"][0]["beat"]["D"] = {"BD": "x...x.....x.....", "CH": "x.x.x.x.x.x.x.x."}
    slot = spec["slots"][0]

    def route(**kw):
        slot.pop("intro", None), slot.pop("lead_out", None)
        slot.update(kw)
        (e,) = rework.plan(spec, d)
        return [(r["variation"], r["role"]) for r in e["route"]], e

    plain, e = route()
    assert all(role != "lead-out" for _, role in plain)
    assert plain == [("A", "intro"), ("D", "main"), ("C", "break (no kick)"), ("B", "drop")]
    assert (e["intro"], e["lead_out"]) == (None, None)
    got, e = route(lead_out="D")
    assert got == [("A", "intro"), ("C", "break (no kick)"), ("B", "drop"), ("D", "lead-out")]
    assert e["lead_out"] == "D" and e["route"][-1]["hits"] == 11
    got, _ = route(intro="C", lead_out="D")                    # C has no kick: the intro all the same
    assert got == [("C", "intro"), ("A", "main"), ("B", "drop"), ("D", "lead-out")]
    got, _ = route(intro="C")                                  # and no longer the break
    assert got[0] == ("C", "intro") and all(role != "break (no kick)" for _, role in got)
    with pytest.raises(rework.ReworkError, match="lead_out E holds no hit"):
        route(lead_out="E")
    with pytest.raises(rework.ReworkError, match="intro F holds no hit"):
        route(intro="F")


@pytest.mark.parametrize("change, why", [({"lead_out": "Z"}, "lead_out is one variation"),
                                         ({"lead_out": "HG"}, "lead_out is one variation"),
                                         ({"intro": 1}, "intro is one variation"),
                                         ({"intro": "A", "lead_out": "A"}, "intro and lead_out are both A")])
def test_the_spec_refuses_a_bad_intro_or_lead_out(tmp_path, change, why):
    with pytest.raises(rework.ReworkError, match=why):
        _load(tmp_path, {**SLOT, "beat": {"A": {"BD": HIT}}, **change})
    ok = _load(tmp_path, {**SLOT, "beat": {"A": {"BD": HIT}, "H": {"CH": HIT}}, "intro": "A", "lead_out": "H"})
    assert (ok["slots"][0]["intro"], ok["slots"][0]["lead_out"]) == ("A", "H")


def test_a_from_scratch_cue_sheet_leaves_the_fill_ins_alone_and_a_copy_keeps_its_fills(scratch, survey):
    from datetime import date
    from tr8s.cuesheet import _no_fills, _transition, render_rework
    d, spec, _ = scratch
    spec["slots"][0]["lead_out"] = "C"
    (e,) = rework.plan(spec, d)
    assert _no_fills(e)
    md = render_rework(spec, [e], date(2026, 11, 29))
    assert "leave AUTO FILL IN off: this pattern's fill-ins are empty" in md
    assert "send a fill (MANUAL TRIG) every 8 bars" not in md
    nxt = {"bpm": 125, "panel": "2-09", "name": "02 NEXT"}
    out = " ".join(_transition(e, nxt))
    assert "No MANUAL TRIG fills" in out and "FILL IN type to SCATTER" in out
    assert "press the next pad during the final bar. Keep the kick running" in out
    assert "**Main:** AUTO FILL IN on" not in md
    assert "- **Lead-out:** C closes the route for 8 bars" in md and "| lead-out | 8 |" in md
    assert "press the next pad during its final bar" not in md             # the last pattern: no next pad
    assert "- **Lead-out:** C closes the route for 8 bars: press it from the last peak, then let it ring and " \
           "press STOP on a 1." in md
    assert "Last pattern. The route ends on its lead-out, C: let it ring and press STOP on a 1." in md
    assert "kick fader's track" not in md and "Keep the kick running" not in md
    assert "- **Intro:** mute everything but the kick and one hat" in md       # no `intro`: the usual advice
    spec["slots"][0]["intro"] = "A"
    (e,) = rework.plan(spec, d)
    assert "- **Intro:** A opens the route" in render_rework(spec, [e], date(2026, 11, 29))
    assert "without the kick" not in render_rework(spec, [e], date(2026, 11, 29))

    sd, sspec, _ = survey                                                 # a copied slot is as before
    (c,) = rework.plan(sspec, sd)
    assert not _no_fills(c)
    md = render_rework(sspec, [c], date(2026, 11, 29))
    assert "**Main:** AUTO FILL IN on (16 bars)" in md and "SCATTER" not in md
    assert "send a fill (MANUAL TRIG) every 8 bars" in " ".join(_transition(c, nxt))
    assert "SCATTER" not in " ".join(_transition(c, nxt)) and "Lead-out" not in md


def test_an_808_line_is_written_in_fine_tune_against_the_measured_root(scratch):
    d, spec, donor = scratch
    (e,) = rework.plan(_with_line(spec), d)
    assert e["line_root"] == "F1" and "line_blocked" not in e
    assert e["roles"]["MT"] == "acid" and e["tune_lines"] == ["MT"] and "MT" in e["sounding"]
    assert e["tune_offsets"] == sorted({round(round(s * 24.3) / 24.3, 2) for s in LINE_SEMIS.values()})
    assert "line on MT in B C" in rework.writes([e])[-1]
    dev, t = _scratch_device(donor)
    assert _build(dev, [e], d)["failed"] is None
    out = Pattern.from_bytes(t.slots["pattern"][23])
    for var in "BC":
        for n in range(16):
            tune = out.get_motion(var, "MT", n)["tune"]
            if n in LINE_SEMIS:                                  # soften leaves the line alone
                assert tune == round(LINE_SEMIS[n] * 24.3), (var, n)
                assert out.get_step(var, "MT", n)["velocity"] == 100
            else:
                assert tune is None and out.get_step(var, "MT", n)["velocity"] == 0
        assert out.get_steps(var, "CH") == BEAT[var]["CH"]
    assert out.get_steps("A", "MT") == "." * 16 and out.get_motion("A", "MT", 0)["mask"] == 0


@pytest.mark.parametrize("asked, written", [(None, 100), (100, 100), (55, 55)])
def test_a_lines_velocity_is_written_as_asked(scratch, asked, written):
    d, spec, donor = scratch
    line = LINE if asked is None else {**LINE, "velocity": asked}
    (e,) = rework.plan(_with_line(spec, line=line), d)
    p = rework.build_pattern(donor, dict(e))
    assert {p.get_step(v, "MT", n)["velocity"] for v in "BC" for n in LINE_SEMIS} == {written}


@pytest.mark.parametrize("root, clear", [(None, True), ("F1", False)])
def test_a_line_without_a_measured_root_is_planned_without_it_and_never_built(scratch, root, clear):
    d, spec, donor = scratch
    (e,) = rework.plan(_with_line(spec, root=root, clear=clear), d)
    assert "tr8s roots SPEC --slot 2-08" in e["line_blocked"] and "line_root" not in e
    assert e["tune_lines"] == [] and "MT" not in e["sounding"]
    assert "refused: the root of 'Test Bass' is not measured" in rework.writes([e])[-1]
    dev, t = _scratch_device(donor)
    with pytest.raises(rework.ReworkError, match="line cannot be written"):
        _build(dev, [e], d)
    assert t.sent == []
    done = _build(dev, [e], d, kits_only=True)
    assert done["failed"] is None and done["kits"] == [24] and done["patterns"] == []


def test_steps_only_runs_while_the_line_is_blocked(scratch):
    d, spec, donor = scratch
    s = _with_line(spec, root=None)
    s["slots"][0]["steps"] = [{"vars": "A", "inst": "CH", "step": 3, "sub": "1/2"}]
    (e,) = rework.plan(s, d)
    mine = Pattern.from_bytes(donor)
    mine.set_steps("A", "CH", "x.x.............")
    dev, t = make_device(patterns={23: mine.to_bytes()}, kits={})
    done = _build(dev, [e], d, steps_only=True)
    assert done["failed"] is None and done["patterns"] == ["2-08"]
    assert Pattern.from_bytes(t.slots["pattern"][23]).get_step("A", "CH", 2)["sub"] == "1/2"


def test_a_roll_on_a_blocked_lines_note_is_not_a_typo(scratch):
    d, spec, _ = scratch
    s = _with_line(spec, root=None)
    s["slots"][0]["steps"] = [{"vars": "B", "inst": "MT", "step": 5, "sub": "1/2"}]    # a note
    (e,) = rework.plan(s, d)
    assert e["line_blocked"]
    s["slots"][0]["steps"][0]["step"] = 2                                              # a rest
    with pytest.raises(rework.ReworkError, match="no hit: B MT 2"):
        rework.plan(s, d)


def test_a_note_out_of_fine_tunes_reach_is_refused_not_clamped(scratch):
    d, spec, _ = scratch
    line = {"inst": "MT", "notes": {"B": NOTES.replace("F1", "C2")}}                   # +7 from F1
    with pytest.raises(rework.ReworkError, match="^2-08: line, variation B: .*exceeds fine tune"):
        rework.plan(_with_line(spec, line=line), d)


def test_rolls_apply_to_the_beats_hits_and_a_step_with_no_hit_is_refused(scratch):
    d, spec, donor = scratch
    roll = {"vars": "B", "inst": "CH", "steps": [15, 16], "sub": "1/3", "sub_prob": 60, "velocity": 90}
    spec["slots"][0]["steps"] = [roll]
    (e,) = rework.plan(spec, d)
    assert e["step_extras"] == []                             # the spec's own are not "Already there"
    assert "ratchet 1/3" in rework.writes([e])[-1]
    p = rework.build_pattern(donor, dict(e))
    for n in (14, 15):
        st = p.get_step("B", "CH", n)
        assert (st["sub"], st["sub_prob"], st["velocity"]) == ("1/3", 60, 90)
    assert p.get_step("B", "CH", 13)["sub"] is None
    spec["slots"][0]["steps"] = [{**roll, "vars": "AB"}]      # A has no hit on 16
    with pytest.raises(rework.ReworkError, match="no hit: A CH 16"):
        rework.plan(spec, d)


def test_the_cue_sheet_says_a_slot_is_written_from_scratch(scratch):
    from datetime import date
    from tr8s.cuesheet import render_rework
    d, spec, _ = scratch
    spec["slots"][0]["steps"] = [{"vars": "B", "inst": "CH", "step": 15, "sub": "1/3"}]
    md = render_rework(spec, rework.plan(spec, d), date(2026, 11, 29))
    assert "| 124 | 24 | written from scratch on the empty 3-15 |" in md        # the running order
    assert "· energy None · written from scratch on the empty 3-15 · about" in md     # the page
    assert "made from" not in md and "Already there" not in md
    assert "- Added: CH step 15 in B: ratchet 1/3" in md
    assert "- MT (yellow) is silent until its 808 line is written." in md
    assert "Bass voice" not in md


def test_the_cue_sheet_names_the_808_line_once_it_is_written(scratch):
    from datetime import date
    from tr8s.cuesheet import render_rework
    d, spec, _ = scratch
    s = _with_line(spec)
    md = render_rework(s, rework.plan(s, d), date(2026, 11, 29))
    assert "It plays an 808 line written in Fine Tune motion, so its CTRL knob is free" in md
    assert "silent until" not in md and "recorded" not in md.split("### Voices")[1].split("###")[0]


def test_a_spec_file_with_a_copied_and_a_from_scratch_slot_plans_and_builds_offline(tmp_path):
    donor = _empty_donor()
    (tmp_path / "pattern_032.bin").write_bytes(_source())               # 3-01
    (tmp_path / "pattern_033.bin").write_bytes(donor)                   # 3-02
    spec = rework.load_spec(SPEC_FIXTURE)
    copied, e = rework.plan(spec, tmp_path)
    assert not copied.get("from_scratch") and e["from_scratch"]
    assert [(r["variation"], r["role"]) for r in e["route"]] == \
        [("A", "intro"), ("C", "break (no kick)"), ("B", "drop"), ("D", "lead-out")]
    assert e["roles"]["MT"] == "acid" and e["line_root"] == "G1" and "line_blocked" not in e
    assert e["tune_lines"] == ["MT"]
    p = rework.build_pattern(donor, dict(e))
    for v, notes in spec["slots"][1]["line"]["notes"].items():
        assert melody.read(p, v, "MT", "G1", mode="fine").split() == notes.split(), v
    assert p.get_step("B", "CH", 14)["sub"] == "1/2"
    assert all(p.get_steps(b, i) == "." * 16 for b in (8, 9) for i in TRACKS)      # fill-ins stay empty
    fp = rework.fm1_plan(spec, [copied, e])
    assert fp["measure"] == [{"slot": "2-02", "inst": "MT"}]
    muted = fp["slots"][1]
    assert muted["load"] == "B" and all(r["plays"] == [] for r in muted["rows"])


def test_rework_preview_of_a_from_scratch_slot_opens_no_device(scratch, monkeypatch, capsys):
    from tr8s import cli
    d, spec, _ = scratch

    def no_device(*a, **kw):
        raise AssertionError("a preview opened the device")
    monkeypatch.setattr("tr8s.device.Device", no_device)
    monkeypatch.setattr(cli, "studio_running", lambda pidfile=None: 4242)
    spec_file = d / "spec.json"
    spec_file.write_text(json.dumps(dict(spec, survey=str(d))))
    assert cli.main(["rework", str(spec_file), "--preview", "--only", "2-08"]) == 0
    out = capsys.readouterr()
    assert "written from scratch on the empty 3-15  route A=intro" in out.out
    assert "pattern 2-08: written from scratch on the empty 3-15" in out.err


def test_rework_preview_of_a_copied_slot_keeps_its_tempo_and_kit(survey, monkeypatch, capsys):
    from tr8s import cli
    d, spec, _ = survey
    monkeypatch.setattr(cli, "studio_running", lambda pidfile=None: 4242)
    spec_file = d / "spec.json"
    spec_file.write_text(json.dumps(dict(spec, survey=str(d))))
    assert cli.main(["rework", str(spec_file), "--preview"]) == 0
    (e,) = rework.plan(spec, d)
    assert f"copy of 5-01 {e['source_name']!r} ({e['source_tempo']:g}, kit {e['source_kit_panel']})  route " \
        in capsys.readouterr().out


# ------------------------------------------------------------------ INST FX by type name

def _fx_block(code: int, level: int = 1) -> bytes:
    return bytes([code, 0, 0, 0, 0, level]) + bytes(26)


def _fx_donor(d, panel: int, blocks: dict):
    """A made-up surveyed kit: every INST FX block THRU but the given ones."""
    k = Kit.from_bytes(load_fixture_kit())
    k.name = f"FX{panel}"
    for inst in TRACKS:
        k.set_inst_fx(inst, blocks.get(inst, bytes(32)))
    (d / f"kit_{panel - 1:03d}.bin").write_bytes(k.to_bytes())


def test_fx_resolves_to_the_same_instrument_then_the_lowest_kit(tmp_path):
    _fx_donor(tmp_path, 20, {"CH": bytes([12]) + bytes(31)})           # blank: never a donor
    _fx_donor(tmp_path, 30, {"LT": _fx_block(12)})
    _fx_donor(tmp_path, 40, {"HT": _fx_block(12), "CH": _fx_block(12)})
    _fx_donor(tmp_path, 4, {"SD": _fx_block(15), "HT": _fx_block(12)})  # third party
    rows = rework.inst_fx_dir(tmp_path)
    assert rework.resolve_fx(rows, "CRUSHER", "HT") == {"kit": 40, "inst": "HT"}
    assert rework.resolve_fx(rows, "CRUSHER", "BD") == {"kit": 30, "inst": "LT"}
    assert rework.resolve_fx(rows, "CRUSHER", "HT", avoid={40}) == {"kit": 30, "inst": "LT"}
    assert rework.resolve_fx(rows, "CRUSHER", "HT", third_party=True) == {"kit": 4, "inst": "HT"}
    with pytest.raises(rework.ReworkError, match=r"only third-party kits \(4\).*fx_third_party"):
        rework.resolve_fx(rows, "RING MOD", "SD")
    assert rework.resolve_fx(rows, "RING MOD", "SD", third_party=True) == {"kit": 4, "inst": "SD"}
    with pytest.raises(rework.ReworkError, match="no surveyed kit can donate INST FX SPREAD"):
        rework.resolve_fx(rows, "SPREAD", "SD", third_party=True)
    with pytest.raises(rework.ReworkError, match="no INST FX type 'FUZZ'"):
        rework.resolve_fx(rows, "FUZZ", "SD")
    with pytest.raises(rework.ReworkError, match="--kinds kit"):
        rework.resolve_fx([], "CRUSHER", "SD")


@pytest.mark.parametrize("kit, defaults, why", [
    ({"HT": {"tone": "x", "fx": "FUZZ"}}, {}, "no INST FX type 'FUZZ'"),
    ({"HT": {"tone": "x", "fx": "DRIVE", "fx_from": {"kit": 30, "inst": "LT"}}}, {}, "not both"),
    ({"HT": {"tone": "x", "fx": "DRIVE", "fx_third_party": "yes"}}, {}, "true or false"),
    ({"HT": {"tone": "x"}}, {"fx": "FUZZ"}, "no INST FX type 'FUZZ'"),
    ({"HT": {"tone": "x"}}, ["fx"], "kit_defaults is an object"),
    ({"HT": "909 Bass1"}, {}, "slot 8-16: kit is"),
    (["HT"], {}, "slot 8-16: kit is"),
])
def test_a_spec_with_unusable_fx_keys_is_refused(tmp_path, kit, defaults, why):
    f = tmp_path / "spec.json"
    f.write_text(json.dumps({"slots": [{"slot": "8-16", "source": "5-01", "bpm": 130, "label": "T",
                                        "kit": kit}], "kit_defaults": defaults}))
    with pytest.raises(rework.ReworkError, match=why):
        rework.load_spec(f)


@pytest.mark.parametrize("kit, defaults", [
    (None, None),
    ({"HT": {"tone": "x", "fx": "DRIVE", "fx_from": None}}, {}),
    ({"HT": {"tone": "x", "fx": None, "fx_from": None, "fx_third_party": None}}, None),
])
def test_a_null_in_a_spec_is_the_same_as_leaving_it_out(tmp_path, kit, defaults):
    f = tmp_path / "spec.json"
    f.write_text(json.dumps({"slots": [{"slot": "8-16", "source": "5-01", "bpm": 130, "label": "T",
                                        "kit": kit}], "kit_defaults": defaults}))
    rework.load_spec(f)


def test_a_null_fx_key_does_not_replace_a_default():
    assert rework.merge_design({"fx": "CRUSHER"}, {"fx_from": None, "fx": None}) == {"fx": "CRUSHER"}
    assert rework.merge_design({"fx": "CRUSHER"}, {"fx": "THRU"}) == {"fx": "THRU"}   # the way off
    assert rework.merge_design({"fx": None, "decay": 90}, {"tone": "x"}) == {"decay": 90, "tone": "x"}


def _designable(d, spec, kit: dict):
    """Give the made-up survey what designing a kit needs: the blank base kit and a tone list."""
    spec["slots"][0]["kit"] = kit
    spec["base_kit"] = 100
    base = Kit.from_bytes(load_fixture_kit())
    base.name = "DEFAULT"
    for inst in TRACKS:
        base.set_inst_fx(inst, bytes(32))
    (d / "kit_099.bin").write_bytes(base.to_bytes())
    (d / "tones.json").write_text(json.dumps({"0": {"name": "909 Bass1", "type": "ACB"}}))


def test_a_planned_set_takes_its_inst_fx_from_the_survey(survey):
    d, spec, _ = survey
    _designable(d, spec, {"HT": {"tone": "909 Bass1", "fx": "CRUSHER"}, "CH": {"tone": "909 Bass1"}})
    _fx_donor(d, 128, {"HT": _fx_block(12, 9)})                          # the set's own kit
    entries = rework.plan(spec, d)                                       # no donor needed yet
    with pytest.raises(rework.ReworkError, match="8-16: kit HT: .*CRUSHER"):
        rework.design_kits(spec, entries, d)
    _fx_donor(d, 30, {"LT": _fx_block(12, 5)})
    (e,) = entries
    designed, notes = rework.design_kits(spec, entries, d)[e["index"]]
    assert designed.inst_fx("HT") == _fx_block(12, 5)
    assert "HT INST FX CRUSHER from kit 30 FX30/LT" in notes
    assert any("HT INST FX CRUSHER from kit 30/LT" in w for w in rework.writes(entries))
    current = designed.copy()
    current.set_inst_fx("HT", bytes(32))
    current.set_inst_fx("CH", _fx_block(1))                              # set on the panel
    k, what = rework.patch_kit(current, designed, e["kit_design"])
    assert k.inst_fx("HT") == _fx_block(12, 5) and "HT INST FX" in what
    assert k.inst_fx("CH") == _fx_block(1)


@pytest.mark.parametrize("defaults", [{"fx": "CRUSHER"}, {"fx_from": {"kit": 30, "inst": "LT"}}])
def test_a_default_inst_fx_reaches_new_kits_but_never_undoes_a_panel_edit(survey, defaults):
    d, spec, _ = survey
    _designable(d, spec, {"HT": {"tone": "909 Bass1"},
                          "CH": {"tone": "909 Bass1", "fx_from": {"kit": 31, "inst": "LT"}}})
    spec["kit_defaults"] = defaults
    _fx_donor(d, 30, {"LT": _fx_block(12, 5)})
    _fx_donor(d, 31, {"LT": _fx_block(1, 2)})
    entries = rework.plan(spec, d)
    (e,) = entries
    designed, _ = rework.design_kits(spec, entries, d, fresh_kits=True)[e["index"]]
    assert designed.inst_fx("HT") == _fx_block(12, 5)                    # a new kit takes it
    assert designed.inst_fx("CH") == _fx_block(1, 2)                     # its own replaces it
    current = designed.copy()
    current.set_inst_fx("HT", _fx_block(15, 7))                          # set on the panel
    current.set_inst_fx("CH", bytes(32))
    k, what = rework.patch_kit(current, designed, e["kit_design"])
    assert k.inst_fx("HT") == _fx_block(15, 7) and "HT INST FX" not in what
    assert k.inst_fx("CH") == _fx_block(1, 2)
    kind = "CRUSHER " if "fx" in defaults else ""
    for patched in (False, True):                       # designed new, then designed to patch
        if patched:
            rework.design_kits(spec, entries, d)
        kept = "\n".join(rework.writes(entries))
        assert "HT INST FX" not in kept and "only --fresh-kits sets it" in kept
        assert "CH INST FX from kit 31/LT" in kept
    rework.design_kits(spec, entries, d, fresh_kits=True)
    new = "\n".join(rework.writes(entries, fresh_kits=True))
    assert f"HT INST FX {kind}from kit 30/LT" in new and "only --fresh-kits" not in new


@pytest.mark.parametrize("defaults, why", [
    ({"fx": "RING MOD"}, "no surveyed kit can donate INST FX RING MOD"),
    ({"fx_from": {"kit": 30, "inst": "LT"}}, "no survey read of kit 30"),
])
def test_a_default_inst_fx_nothing_can_give_stops_only_a_build_of_new_kits(survey, defaults, why):
    d, spec, _ = survey
    _designable(d, spec, {"HT": {"tone": "909 Bass1"}})          # the only kit read: all THRU
    spec["kit_defaults"] = defaults
    entries = rework.plan(spec, d)
    with pytest.raises(rework.ReworkError, match=why):
        rework.design_kits(spec, entries, d, fresh_kits=True)
    assert rework.design_kits(spec, entries, d)
    assert "only --fresh-kits sets it" in "\n".join(rework.writes(entries))


def test_a_thru_over_a_default_switches_it_off_and_never_undoes_a_panel_edit(survey):
    d, spec, src = survey
    _designable(d, spec, {"HT": {"tone": "909 Bass1", "fx": "THRU"}})
    spec["kit_defaults"] = {"fx": "CRUSHER"}
    _fx_donor(d, 30, {"LT": _fx_block(12, 5)})
    entries = rework.plan(spec, d)
    (e,) = entries
    new, _ = rework.design_kits(spec, entries, d, fresh_kits=True)[e["index"]]
    assert new.inst_fx("HT") == bytes(32)                                # a new kit is THRU
    assert "HT INST FX THRU from kit" in "\n".join(rework.writes(entries, fresh_kits=True))

    designed = rework.design_kits(spec, entries, d)
    kept = "\n".join(rework.writes(entries))
    assert "HT INST FX THRU is not set (only --fresh-kits sets it)" in kept
    assert "HT INST FX THRU from kit" not in kept and "the default INST FX" not in kept
    current = designed[e["index"]][0].copy()
    current.set_inst_fx("HT", _fx_block(10, 7))                          # set on the panel
    d_, t = make_device(patterns={64: src, 127: load_fixture_pattern()},
                        kits={127: current.to_bytes()})
    done = rework.build(d_, entries, d, designed=designed, sleep=lambda s: None,
                        log=lambda *a: None, kits_only=True)
    assert done["failed"] is None
    assert Kit.from_bytes(t.slots["kit"][127]).inst_fx("HT") == _fx_block(10, 7)


def test_an_fx_from_a_thru_block_over_a_default_is_set_on_the_machines_kit(survey):
    d, spec, _ = survey
    _designable(d, spec, {"HT": {"tone": "909 Bass1", "fx_from": {"kit": 30, "inst": "SD"}}})
    spec["kit_defaults"] = {"fx": "CRUSHER"}
    _fx_donor(d, 30, {"LT": _fx_block(12, 5)})                           # its SD is THRU
    entries = rework.plan(spec, d)
    (e,) = entries
    designed, _ = rework.design_kits(spec, entries, d)[e["index"]]
    assert "HT INST FX from kit 30/SD" in "\n".join(rework.writes(entries))
    current = designed.copy()
    current.set_inst_fx("HT", _fx_block(10, 7))                          # set on the panel
    k, what = rework.patch_kit(current, designed, e["kit_design"], fx_off=e["fx_off"])
    assert k.inst_fx("HT") == bytes(32) and "HT INST FX" in what


def test_a_refused_design_leaves_no_inst_fx_donor_on_any_entry(survey):
    d, spec, _ = survey
    _designable(d, spec, {"HT": {"tone": "909 Bass1", "fx": "CRUSHER"}})
    _fx_donor(d, 30, {"LT": _fx_block(12, 5)})
    entries = rework.plan(spec, d)
    (e,) = entries
    rework.design_kits(spec, entries, d)
    assert e["fx_donors"]
    bad = dict(e, index=e["index"] + 1,                                  # a second slot, refused
               kit_design={"HT": {"tone": "909 Bass1", "fx_from": {"kit": 5, "inst": "LT"}}})
    with pytest.raises(rework.ReworkError, match="no survey read of kit 5"):
        rework.design_kits(spec, [e, bad], d)
    assert "fx_donors" not in e and "fx_donors" not in bad


def test_a_thru_with_no_default_is_set_on_the_machines_kit(survey):
    d, spec, _ = survey
    _designable(d, spec, {"HT": {"tone": "909 Bass1", "fx": "THRU"}})
    entries = rework.plan(spec, d)
    (e,) = entries
    designed, _ = rework.design_kits(spec, entries, d)[e["index"]]
    current = designed.copy()
    current.set_inst_fx("HT", _fx_block(10, 7))
    k, what = rework.patch_kit(current, designed, e["kit_design"], fx_off=e["fx_off"])
    assert k.inst_fx("HT") == bytes(32) and "HT INST FX" in what


def test_a_thru_over_a_default_needs_a_donor_only_for_new_kits(survey):
    d, spec, _ = survey
    _designable(d, spec, {"HT": {"tone": "909 Bass1", "fx": "THRU"}})
    spec["kit_defaults"] = {"fx": "DRIVE"}
    base = Kit.from_bytes((d / "kit_099.bin").read_bytes())
    for inst in TRACKS:
        base.set_inst_fx(inst, bytes([12]) + bytes(31))                  # the DEFAULT kit's own
    (d / "kit_099.bin").write_bytes(base.to_bytes())
    _fx_donor(d, 30, {inst: _fx_block(10) for inst in TRACKS})           # no THRU anywhere
    _fx_donor(d, 4, {})                                                  # but in a third-party
    _fx_donor(d, 128, {})                                                # and the set's own kit
    entries = rework.plan(spec, d)
    assert rework.design_kits(spec, entries, d)
    with pytest.raises(rework.ReworkError, match=r"only third-party kits \(4\) hold INST FX THRU"):
        rework.design_kits(spec, entries, d, fresh_kits=True)


def test_designing_again_drops_the_donors_of_the_call_before(survey):
    d, spec, _ = survey
    _designable(d, spec, {"HT": {"tone": "909 Bass1", "fx": "CRUSHER"}})
    _fx_donor(d, 30, {"LT": _fx_block(12, 5)})
    entries = rework.plan(spec, d)
    (e,) = entries
    rework.design_kits(spec, entries, d)
    assert "HT INST FX CRUSHER" in "\n".join(rework.writes(entries))
    del e["kit_design"]["HT"]["fx"]
    rework.design_kits(spec, entries, d)
    assert "INST FX" not in "\n".join(rework.writes(entries))


def test_a_cue_sheet_needs_no_kit_read_for_a_design_that_names_fx(survey, monkeypatch):
    from tr8s import cli
    d, spec, _ = survey
    spec["slots"][0]["kit"] = {"HT": {"tone": "909 Bass1", "fx": "CRUSHER"}}
    monkeypatch.setattr(cli, "studio_running", lambda pidfile=None: 4242)
    spec_file = d / "spec.json"
    spec_file.write_text(json.dumps(dict(spec, survey=str(d))))
    assert cli.main(["rework", str(spec_file), "--sheet"]) == 0

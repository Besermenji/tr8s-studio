"""The survey's analysis is pure: it reads blobs, never the machine."""

import json

from fake import load_fixture_kit, load_fixture_pattern
from tr8s import survey
from tr8s.kit import TRACKS, Kit
from tr8s.pattern import Pattern


def test_a_real_pattern_is_analysed():
    r = survey.analyse_pattern(load_fixture_pattern(), slot=0)
    assert r["panel"] == "1-01" and r["name"] == "Sakura" and r["tempo"] == 190.0
    assert set(r["scores"]) == {"hard", "dnb", "light", "acid", "poly"}
    assert all(0 <= v <= 1 for v in r["scores"].values())


def test_odd_cycles_and_four_on_the_floor_are_found():
    p = Pattern.from_bytes(load_fixture_pattern())
    for v in "ABCDEFGH":
        p.clear_variation(v)
        p.set_steps(v, "BD", "x...x...x...x...")
        p.set_steps(v, "RS", "x..x..x..x..x..x")        # a 3-cycle against the 16
    p.tempo = 140
    r = survey.analyse_pattern(p.to_bytes())
    assert r["uses_all_eight"]
    assert "RS/3" in r["poly_tracks"]
    assert r["detail"]["A"]["four_floor"]
    assert r["scores"]["hard"] > r["scores"]["dnb"]


def test_misaligned_files_are_reported_not_skipped(tmp_path):
    good = load_fixture_pattern()
    (tmp_path / "pattern_000.bin").write_bytes(good)
    (tmp_path / "pattern_001.bin").write_bytes(good[2000:] + bytes(2000))
    rows = survey.analyse_dir(tmp_path)
    assert rows[0]["name"] == "Sakura"
    assert "misaligned" in rows[1]["error"]
    md = survey.report(rows)
    assert "1 refused" in md and "## Top poly" in md


def test_an_empty_slot_is_listed_as_empty_and_never_scored():
    p = Pattern.from_bytes(load_fixture_pattern())
    for blk in range(10):
        p.clear_variation(blk)
    r = survey.analyse_pattern(p.to_bytes(), slot=127)
    assert r["empty"] and "scores" not in r
    md = survey.report([r, survey.analyse_pattern(load_fixture_pattern(), slot=0)])
    assert "## Empty slots" in md and "8-16" in md.split("## Empty slots")[1]


def test_reading_tones_makes_a_new_survey_directory(tmp_path):
    from tr8s import survey

    class T:
        def read_blob(self, kind, i, timeout=8):
            return b"909 Bass1".ljust(16, b" ") + bytes((0, 1)) + bytes(18)

    class Dev:
        transport = T()
    path = tmp_path / "survey" / "2026-11-28" / "tones.json"
    r = survey.read_tones(Dev(), 0, 1, path, sleep=lambda s: None)
    assert r["read"] == 2 and path.is_file()


def _fx_kit(path, name, blocks):
    """A made-up kit on disk: the fixture kit, every INST FX block THRU but the given ones."""
    k = Kit.from_bytes(load_fixture_kit())
    k.name = name
    for inst in TRACKS:
        k.set_inst_fx(inst, bytes(32))
    for inst, block in blocks.items():
        k.set_inst_fx(inst, block)
    path.write_bytes(k.to_bytes())


def test_inst_fx_survey_says_which_kit_and_instrument_holds_each_type(tmp_path):
    set_up = bytes([12, 0, 0, 0, 0, 7]) + bytes(26)                    # CRUSHER with a parameter
    _fx_kit(tmp_path / "kit_002.bin", "FXA", {"LT": set_up})            # panel 3: third party
    _fx_kit(tmp_path / "kit_040.bin", "FXB", {"CH": bytes([12]) + bytes(31)})
    (tmp_path / "kit_041.bin").write_bytes(b"short")
    rows = survey.inst_fx_dir(tmp_path)
    by = {(r["kit"], r["inst"]): r for r in rows if "error" not in r}
    assert by[3, "LT"]["type"] == "CRUSHER" and by[3, "LT"]["third_party"] and not by[3, "LT"]["blank"]
    assert by[41, "CH"]["blank"] and not by[41, "CH"]["third_party"]
    assert by[41, "BD"]["type"] == "THRU" and not by[41, "BD"]["blank"]
    assert [r["kit"] for r in rows if "error" in r] == [42]
    md = survey.inst_fx_report(rows)
    assert "## CRUSHER" in md and "## THRU" in md and "## DRIVE" not in md
    assert "| 3 (third party) | FXA | LT |" in md and "| 41 | FXB | CH (blank) |" in md
    assert "2 kits read, 1 refused" in md and "- kit_041.bin: " in md


def test_a_stray_file_among_the_kit_reads_is_listed_not_fatal(tmp_path):
    from tr8s import rework
    _fx_kit(tmp_path / "kit_040.bin", "FXB", {})
    _fx_kit(tmp_path / "kit_012_old.bin", "FXC", {})
    _fx_kit(tmp_path / "kit_base.bin", "FXD", {})
    rows = survey.inst_fx_dir(tmp_path)
    assert {r["kit"] for r in rows if "error" not in r} == {41}
    assert [r["file"] for r in rows if "error" in r] == ["kit_012_old.bin", "kit_base.bin"]
    assert "- kit_base.bin: not named kit_NNN.bin" in survey.inst_fx_report(rows)
    assert rework.sample_donors(tmp_path, {}) == {}


def test_survey_of_kits_refuses_a_directory_with_no_kit_read(tmp_path, monkeypatch, capsys):
    from tr8s import cli
    monkeypatch.setattr(cli, "studio_running", lambda pidfile=None: None)
    new = tmp_path / "new"
    assert cli.main(["survey", "--dir", str(new), "--kinds", "kit"]) == 1
    assert "--read --kinds kit" in capsys.readouterr().err and not new.exists()


def test_survey_of_kits_writes_the_inst_fx_report_offline(tmp_path, monkeypatch):
    from tr8s import cli

    def no_device(*a, **k):
        raise AssertionError("the machine was opened")
    monkeypatch.setattr("tr8s.device.Device", no_device)
    monkeypatch.setattr(cli, "studio_running", lambda pidfile=None: None)
    _fx_kit(tmp_path / "kit_040.bin", "FXB", {})
    assert cli.main(["survey", "--dir", str(tmp_path), "--kinds", "kit"]) == 0
    assert "## THRU" in (tmp_path / "inst_fx.md").read_text()
    assert len(json.loads((tmp_path / "inst_fx.json").read_text())) == len(TRACKS)

"""Tests for legal_ai/practice_pack.py: house style, the check of a style note, and the practice pack."""

import json
import re
import shutil
from pathlib import Path

import pytest
from helpers import REPO, Q, restart

import demo
from demo import quote_only
from legal_ai import practice_pack
from legal_ai.app import App
from legal_ai.crypto_store import OldBackup
from legal_ai.gate import PARTNERS
from legal_ai.ingest import norm
from legal_ai.practice_pack import NoteRefused, fitting, learn, pack, pack_bytes, problems
from legal_ai.retrieve import HashEmbedder
from legal_ai.seed import load_core


# ---- house style (R1 together with R2) -------------------------------------------------------------------------------
def test_style_follows_team_conflicts_and_erasure(world):
    world.add_style("c_ma", "ma", "Write Clause, Risk, Recommendation.", "partner.ma")
    world.add_style("c_dr", "dr", "Start each entry with the date.", "partner.dr")
    world.ask("alice", "m_acme", Q)
    assert "Clause, Risk" in world.seen["style"] and "Start each entry" not in world.seen["style"]
    assert world.audit.records()[-1]["state"]["style"] == [world.key_folder.fingerprint("matter", "c_ma")]
    world.gate.add_conflict("c_ma", "m_acme")
    world.ask("alice", "m_acme", Q)
    assert "Recommendation." not in world.seen["style"]
    world.gate.conflicts.clear()
    world.revoke("c_ma")
    world.ask("alice", "m_acme", Q)
    assert "Recommendation." not in world.seen["style"] and "c_ma" not in world.store.matters()
    with pytest.raises(ValueError):
        world.add_style("c_bad", "ma", "We settled at HK$9,000,000.", "partner.ma")


PARTIES = [
    {"role": "client", "name": "Acme Holdings Limited", "name_zh": "頂峰控股有限公司"},
    {"role": "other side", "name": "Ms Lau Siu Fong", "name_zh": "劉小芳"},
]
CLOSED_FILE = (
    "The Buyer may end the agreement if the licence of the warehouse is not renewed in time.\n"
    "建議：要求賣方在完成前續牌，並就任何罰款向買方作出彌償。"
)


# ---- the check of a style note (R1, R2) ------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "note,rule",
    [
        ("Acme Holdings settled for eight million dollars.", "amount"),
        ("Offer HK$5,000 first.", "amount"),
        ("先提出八百萬元。", "amount"),
        ("Say 1.2 million.", "amount"),
        ("Offer half a million.", "amount"),
        ("Cap it at 10%.", "percentage"),
        ("Cap it at ten per cent.", "percentage"),
        ("上限為百分之十。", "percentage"),
        ("As we did on 3 March 2021.", "date"),
        ("As we did in March 2021.", "date"),
        ("一如二〇二一年三月三日。", "date"),
        ("As on 2021-03-03.", "date"),
        ("As we did in 2021.", "date"),
        ("Follow the Acme deal.", "name of a party"),
        ("Follow the ACME HOLDINGS deal.", "name of a party"),
        ("As for Ms Lau.", "name of a party"),
        ("As for Siu Fong.", "name of a party"),
        ("一如頂峰一案。", "name of a party"),
        ("一如劉小芳一案。", "name of a party"),
        ("一如劉女士一案。", "name of a party"),
        ("Write to Borealis Foods Ltd first.", "name of a company"),
        ("Write to Borealis Limited first.", "name of a company"),
        ("先致函北極食品有限公司。", "name of a company"),
        ("Write that the Buyer may end the agreement if the licence fails.", "words copied from a file"),
        ("要求賣方在完成前續牌，並就任何罰款", "words copied from a file"),
    ],
)
def test_style_note_with_a_client_fact_is_refused(note, rule):
    found = problems(note, PARTIES, [CLOSED_FILE])
    assert rule in {r for r, _ in found} and all(norm(words).lower() in norm(note).lower() for _, words in found), found


@pytest.mark.parametrize(
    "note",
    [
        "Use three short lines and one table. Write limited liability in full.",
        "The Buyer may end the agreement if a seller agrees.",  # seven words of the file in a row
        "要求賣方在完成前續牌，並就任何",
        "Put the date first, then the event. It may help to number the lines.",
        "Number each risk 1, 2, 3.",
    ],
)
def test_a_note_about_style_only_is_accepted(note):
    assert problems(note, PARTIES, [CLOSED_FILE]) == []


def test_the_four_notes_of_the_dataset_still_pass(firm_notes):
    assert sorted(firm_notes._styles) == ["C-2020-031", "C-2021-008", "C-2022-004", "C-2023-017"]


def test_a_refused_note_changes_nothing_and_the_log_keeps_only_the_rule(firm_notes):
    before = firm_notes._style_for("ma", "M-2025-014")
    for note, rule in (
        ("Do it as for Larkspur.", "name of a party"),
        ("Write that two licences ran out on the last day, and the Sellers have not told the Buyer.", "words copied from a file"),
    ):
        with pytest.raises(NoteRefused) as e:
            firm_notes.add_style("C-2021-008", "ma", note, "partner.ma")
        rec = firm_notes.audit.records()[-1]
        assert (rec["outcome"], rec["rules"], rec["user"], rec["matter"]) == ("style_refused", [rule], "partner.ma", "C-2021-008")
        assert (
            "Larkspur" not in str(e.value) and "Sellers" not in str(e.value) and e.value.found
        )  # the words are for the partner, not for an error message
    assert firm_notes._style_for("ma", "M-2025-014") == before and "Larkspur" not in Path(firm_notes.audit.path).read_text(encoding="utf-8")


@pytest.mark.parametrize("who", ["amy.wong", "partner.dr", "risk.partner", "partner"])
def test_only_a_partner_of_the_team_approves_a_note(firm_notes, who):
    with pytest.raises(PermissionError):
        firm_notes.add_style("C-2021-008", "ma", "Use short sentences.", who)
    assert firm_notes.audit.records()[-1]["outcome"] == "denied"


def test_a_partner_adds_a_note_in_the_demo_and_sees_what_is_wrong(firm_notes, capsys):
    d = demo.Demo(firm_notes)

    def out(line):
        capsys.readouterr()
        d.do(line)
        return capsys.readouterr().out

    d.do("/as partner.ma")
    said = out("/note C-2021-008 Ask Ms Yuen for HK$5,000 first.")
    assert "REFUSED" in said and "name of a party: Yuen" in said and "amount: HK$5,000" in said
    assert "approved" in out("/note c-2021-008 Keep each recommendation to one line.")
    style = firm_notes._style_for("ma", "M-2025-014")[0]
    assert (
        "Keep each recommendation to one line." in style and "Risk notes use three short lines" in style
    )  # it does not replace the first one
    for line in (
        "/note C-2020-031 Use short sentences.",
        "/note M-2025-014 Use short sentences.",
        "/note C-9999-999 Use short sentences.",
    ):  # another team, a live matter, unknown
        assert "approved" not in out(line)
    d.do("/as amy.wong M-2025-014")
    assert "REFUSED" in out("/note C-2021-008 Use short sentences.")
    firm_notes.revoke("C-2021-008")
    d.do("/as partner.ma")
    assert "approved" not in out("/note C-2021-008 Use short sentences.")


def test_a_note_of_the_partner_is_still_there_after_a_restart_and_the_files_must_be_readable(firm_notes, small):
    firm_notes.note("partner.ma", "C-2021-008", "Keep each recommendation to one line.")
    app = restart(firm_notes)
    load_core(app, small)
    assert "Keep each recommendation to one line." in app._style_for("ma", "M-2025-014")[0]
    shutil.rmtree(small / "synthetic/closed/C-2021-008")
    with pytest.raises(ValueError, match="cannot be read"):
        app.note("partner.ma", "C-2021-008", "Use short sentences.")  # without the files nobody can say what was copied


CLOSED = json.loads((REPO / "dataset/synthetic/closed_matters.json").read_text(encoding="utf-8"))
TEAM_OF = {c["matter"]: c["team"] for c in CLOSED}


def values(items, what):
    return {i["value"]: i["matters"] for i in items if i["what"] == what}


def full_pack(app, team):
    return app.pack(next(p for p, t in PARTNERS.items() if t == team))


# ---- the practice pack of a team (R1, R2) ----------------------------------------------------------------------------
def test_the_first_packs_hold_only_what_two_clients_show(firm_notes):
    ma, dr = full_pack(firm_notes, "ma"), full_pack(firm_notes, "dr")
    assert values(ma, "term") == {
        "warranty (保證)": 3,
        "indemnity (彌償)": 3,
        "completion (完成)": 3,
        "material adverse change (重大不利變動)": 2,
        "disclosure letter (披露函)": 2,
    }
    assert values(ma, "party") == {"the Buyer": 3, "the Sellers": 3, "買方": 2, "賣方": 2}
    assert values(ma, "headings")["Clause, Risk, Recommendation"] == 2 and values(ma, "headings")["條款, 風險, 建議"] == 2
    assert values(dr, "headings")["Date, Document, Event"] == 2 and values(dr, "headings")["爭議點, 簡短答覆, 依據, 下一步"] == 2
    assert (
        any("year-month-day" in v for v in values(dr, "dates"))
        and any("day, month as a word, year" in v for v in values(ma, "dates"))
        and values(ma, "amounts")
    )
    text = "".join(pack_bytes(full_pack(firm_notes, t)).decode() for t in PARTNERS.values())
    for one_client in ("鎖箱機制", "資產凍結令", "花園假期", "共存協議", "million"):  # the habit that only one matter of the team has
        assert one_client not in text
    for c in CLOSED:  # and no fact of any client
        assert not problems(text, c["parties"]), c["matter"]
    assert all(i["approved"] for t in PARTNERS.values() for i in full_pack(firm_notes, t))


NOTE = "RISK NOTE\nInternal. Dated 1 May 2021.\n\nClause: {0}\nRisk: the Buyer may lose it.\n"


def habits_of(client, text, zh=""):
    return learn(
        [{"role": "client", "name": client, "name_zh": zh}, {"role": "witness", "name": "Captain Rao", "name_zh": "饒船長"}],
        [NOTE.format(text)],
    )


def test_one_client_alone_brings_nothing_into_a_pack():
    a, again, b = (
        habits_of(c, "an escrow (託管) applies.", zh)
        for c, zh in (("Acme Holdings Limited", "頂峰控股有限公司"), ("ACME Ltd", ""), ("Borealis Limited", "北極有限公司"))
    )
    assert pack({"C-1": a, "C-2": again}) == []  # two matters, but the same client
    assert "escrow (託管)" in values(pack({"C-1": a, "C-3": b}), "term")
    joint = learn(
        [{"role": "client", "name": "Acme Limited"}, {"role": "client", "name": "Borealis Limited"}],
        [NOTE.format("an escrow (託管) applies.")],
    )
    assert pack({"C-1": joint}) == [] and pack({"C-1": joint, "C-3": b}) == []  # Borealis alone could have brought it in


def test_a_habit_with_a_client_fact_is_never_learned():
    h = json.dumps(
        habits_of("Acme Holdings Limited", "the Acme licence (頂峰牌照) and Rao report (饒船長報告) and a cold room (冷庫) count.")[
            "habits"
        ],
        ensure_ascii=False,
    )
    assert "cold room" in h and "Acme" not in h and "acme" not in h and "頂峰" not in h and "rao" not in h.lower() and "饒船長" not in h
    assert "Acme" not in json.dumps(
        learn([{"role": "client", "name": "Acme Limited"}], ["ACME REPORT\n\nAcme risk: high.\nRisk: low.\n"])["habits"], ensure_ascii=False
    )


def test_the_habits_of_a_matter_hold_no_client_name_also_under_its_key(firm_notes):
    for c in CLOSED:
        saved = json.dumps(firm_notes.store.load(c["matter"], "habits")["learned"], ensure_ascii=False)
        assert not problems(re.sub('"[0-9a-f]{64}"', '""', saved), c["parties"]), c["matter"]
        assert all(re.fullmatch("[0-9a-f]{64}", x) for x in json.loads(saved)["clients"]), c["matter"]


def test_the_common_words_before_the_bracket_make_the_term():
    a, b, c = (
        habits_of("Acme Limited", "it holds the sole warranty (保證) here."),
        habits_of("Borealis Limited", "a product warranty (保證)."),
        habits_of("Corvus Limited", "wages in lieu of notice (代通知金)"),
    )
    d = habits_of("Delphi Limited", "Wages in lieu of notice (代通知金) are due.")
    assert values(pack({"C-1": a, "C-2": b, "C-3": c, "C-4": d}), "term") == {"warranty (保證)": 2, "wages in lieu of notice (代通知金)": 2}
    one, two = habits_of("Echo Limited", "a deposit (按金) is due."), habits_of("Fox Limited", "a deposit (按金) is due.")
    three = [habits_of(f"{n} Limited", "a deposit (訂金) is due.") for n in ("Gale", "Hawk", "Iris")]
    both = {"C-1": one, "C-2": two, **{f"C-{i}": h for i, h in enumerate(three, 3)}}
    assert values(pack(both), "term") == {"deposit (訂金)": 3}  # one Chinese term for an English one: the most matters win
    assert pack_bytes(pack(both)) == pack_bytes(pack(dict(reversed(both.items()))))


@pytest.mark.parametrize("matter", sorted(TEAM_OF))
def test_pack_after_withdrawal_equals_a_pack_built_without_that_matter(small, tmp_path, matter):
    def start(name, dataset, **more):
        app = App(tmp_path / name / "run", tmp_path / name / "keys", HashEmbedder(), quote_only, **more)
        load_core(app, dataset)
        return app

    whole = start("whole", small, backups=tmp_path / "backups")
    whole.backup(tmp_path / "before")
    had = {t: full_pack(whole, t) for t in PARTNERS.values()}
    whole.revoke(matter)
    without = shutil.copytree(small, tmp_path / "less") / "synthetic"
    (without / "closed_matters.json").write_text(json.dumps([c for c in CLOSED if c["matter"] != matter]), encoding="utf-8")
    styles = json.loads((without / "closed_matter_styles.json").read_text(encoding="utf-8"))
    (without / "closed_matter_styles.json").write_text(json.dumps([s for s in styles if s["matter"] != matter]), encoding="utf-8")
    shutil.rmtree(without / "closed" / matter)
    never = start("never", without.parent)
    want = {t: pack_bytes(full_pack(never, t)) for t in PARTNERS.values()}

    def same(app):
        return {t: pack_bytes(full_pack(app, t)) for t in PARTNERS.values()} == want

    assert same(whole)
    team = TEAM_OF[matter]

    def keys(items):
        return {(i["what"], i["value"]) for i in items}

    out = len(keys(had[team]) - keys(json.loads(want[team])))
    assert out > 0 and f"- {out} item{'s' * (out > 1)} of the practice pack of the team" in whole.certificate(matter)
    read = []
    shutil.rmtree(small / "synthetic/closed" / matter)  # the next start would fail if it read the files again
    again = restart(whole)
    assert same(again)  # from the habits alone, before the dataset is loaded
    load_core(again, small, read.append)
    assert same(again) and any("REFUSED" in line and matter in line for line in read)
    again.close()
    with pytest.raises(OldBackup):
        App(tmp_path / "before", tmp_path / "whole" / "keys", HashEmbedder(), quote_only)
    newest = App(next((tmp_path / "backups").iterdir()), tmp_path / "whole" / "keys", HashEmbedder(), quote_only)
    assert same(newest)


def more_closed(app, matters):
    """matters: number -> (client, text). They come into the team ma after the first packs were approved."""
    files = {m: ([{"role": "client", "name": client}], [NOTE.format(text)]) for m, (client, text) in matters.items()}
    old, app.read_closed = app.read_closed, lambda m: files[m] if m in files else old(m)
    for m in files:
        app.add_closed(m, "ma")


def waiting(app):
    return {i["value"] for i in app.pack("partner.ma") if not i["approved"]}


def test_an_item_that_comes_in_through_a_withdrawal_waits_for_the_partner(firm_notes, small):
    texts = {
        "C-3001": ("Gale Limited", "訂金"),
        "C-3002": ("Hawk Limited", "訂金"),
        "C-3003": ("Iris Limited", "訂金"),
        "C-3004": ("Echo Limited", "按金"),
        "C-3005": ("Fox Limited", "按金"),
    }
    more_closed(firm_notes, {m: (c, f"a deposit ({zh}) is due.") for m, (c, zh) in texts.items()})
    assert "deposit (訂金)" in waiting(firm_notes) and "deposit (訂金)" not in given(firm_notes, "M-2025-014", "Is the deposit due?")
    firm_notes.approve_pack("partner.ma", firm_notes.pack_seen("partner.ma"))
    assert waiting(firm_notes) == set() and "deposit (訂金)" in given(firm_notes, "M-2025-014", "Is the deposit due?")
    firm_notes.revoke("C-3001")
    firm_notes.revoke("C-3002")  # now two matters say 按金 and one 訂金
    assert waiting(firm_notes) == {"deposit (按金)"} and "deposit" not in given(firm_notes, "M-2025-014", "Is the deposit due?").lower()
    app = restart(firm_notes)
    load_core(app, small)
    assert waiting(app) == {"deposit (按金)"}  # a new start approves nothing


def given(app, matter, question, user="edward.tam"):
    """What the model gets as house style for this question."""
    seen = {}
    app.generate = lambda q, hits, style: seen.update(style=style) or {"claims": []}
    app.ask(user, matter, question)
    return seen["style"]


def test_the_partner_approves_what_was_shown_and_nobody_else_does(firm_notes, capsys):
    more_closed(firm_notes, {"C-3001": ("Gale Limited", "an escrow (託管)."), "C-3002": ("Hawk Limited", "an escrow (託管).")})
    seen = firm_notes.pack_seen("partner.ma")
    for who in ("amy.wong", "partner.dr", "risk.partner"):
        if who != "partner.dr":
            with pytest.raises(PermissionError):
                firm_notes.pack(who)
        with pytest.raises(PermissionError if who != "partner.dr" else ValueError):  # partner.dr has a pack, but not this one
            firm_notes.approve_pack(who, seen)
    more_closed(firm_notes, {"C-3003": ("Iris Limited", "a novation (約務更替)."), "C-3004": ("Kite Limited", "a novation (約務更替).")})
    with pytest.raises(ValueError, match="changed"):
        firm_notes.approve_pack("partner.ma", seen)
    d = demo.Demo(firm_notes)
    d.do("/as partner.ma")
    capsys.readouterr()
    d.do("/pack approve")
    assert "look at it first" in capsys.readouterr().out.lower() and waiting(firm_notes)
    d.do("/pack")
    out = capsys.readouterr().out
    assert "Clause, Risk   (4 matters)   WAITS" in out  # these four outvote the headings of the first pack
    assert "novation (約務更替)" in out and "2 matters" in out and "WAITS" in out and "C-3003" not in out
    d.do("/pack approve")
    assert "approved" in capsys.readouterr().out and not waiting(firm_notes)
    rec = firm_notes.audit.records()[-1]
    assert (rec["outcome"], rec["user"], rec["items"]) == ("pack_approved", "partner.ma", 3) and "novation" not in json.dumps(rec)
    first = [r for r in firm_notes.audit.records() if r["outcome"] == "pack_approved" and r.get("by")]
    assert {r["user"] for r in first} == set(PARTNERS) and {r["by"] for r in first} == {"the first start"}
    d.do("/as amy.wong M-2025-014")
    capsys.readouterr()
    d.do("/pack")
    assert "REFUSED" in capsys.readouterr().out


def test_the_model_gets_only_what_fits_the_question(firm_notes):
    style = given(firm_notes, "M-2025-014", "Is the indemnity capped, and who pays the purchase price?")
    assert style.endswith(practice_pack.NAMES)
    style = "\n".join(x for x in style.split("\n") if "of the team" in x)  # without the approved notes
    assert "indemnity (彌償)" in style and "the Buyer" in style
    assert (
        "買方" not in style and "Clause, Risk" not in style and "year" not in style
    )  # the language of the question; the headings and the forms wait
    assert fitting(full_pack(firm_notes, "ma"), "When was the letter sent?", ["The Landlord wrote on Monday."], "en") == []
    assert "買方" in given(firm_notes, "M-2025-014", "買方要付多少價款？")
    words = [
        "escrow (託管)",
        "novation (約務更替)",
        "set-off (抵銷)",
        "lien (留置權)",
        "earn-out (獲利能力付款)",
        "charge (押記)",
        "waiver (寬免)",
        "tenor (年期)",
    ]
    more_closed(firm_notes, {f"C-300{i}": (f"{c} Limited", ". ".join(f"the {w}" for w in words)) for i, c in enumerate(("Gale", "Hawk"))})
    firm_notes.approve_pack("partner.ma", firm_notes.pack_seen("partner.ma"))
    style = given(
        firm_notes, "M-2025-014", "Is there an escrow, a novation, a set-off, a lien, an earn-out, a charge, a waiver or a tenor?"
    )
    assert sum(w in style for w in words) == 6


def test_a_question_for_a_name_still_gets_the_name(firm_notes):
    def names_it(q, hits, style):
        assert "never the party names" in style and style.index("never the party names") < style.index(
            "give the name"
        )  # the last word counts
        i, h = next((i, h) for i, h in enumerate(hits, 1) if "Orion Meridian" in h["parent"])
        at = h["parent"].index("Orion Meridian")
        return {
            "claims": [
                {"text": "The Buyer is Orion Meridian.", "source": f"S{i}", "quote": norm(h["parent"][at : at + 60]).rsplit(" ", 1)[0]}
            ]
        }

    firm_notes.generate = names_it
    r = firm_notes.ask("amy.wong", "M-2025-014", "Who is the Purchaser, Orion Meridian or another company?")
    assert r["answer"][0]["text"] == "The Buyer is Orion Meridian."


def test_an_item_from_two_matters_is_not_used_against_a_conflict(firm_notes):
    q = "Is there a material adverse change?"
    assert "material adverse change (重大不利變動)" in given(firm_notes, "M-2025-014", q)
    user = "amy.wong"
    style = given(firm_notes, "M-2025-033", q, user)
    assert "重大不利變動" not in style  # only C-2021-008 and C-2023-017 show it, and C-2023-017 conflicts
    assert "warranty (保證)" in given(firm_notes, "M-2025-033", "Is there a warranty?", user)  # two others show it


def test_a_conflict_with_an_earlier_matter_of_the_lawyer_counts_too(firm_notes):
    user = "edward.tam"
    q = "Is there a material adverse change?"
    assert "重大不利變動" in given(firm_notes, "M-2025-014", q, user)
    firm_notes.gate.history[user].add("M-2025-033")
    assert "重大不利變動" not in given(firm_notes, "M-2025-014", q, user)


def test_the_pack_is_never_on_the_disk_and_the_log_has_only_a_fingerprint(firm_notes, capsys):
    q = "Is the indemnity capped?"
    given(firm_notes, "M-2025-014", q, "edward.tam")
    rec = firm_notes.audit.records()[-1]
    assert re.fullmatch("[0-9a-f]{64}", rec["state"]["pack"])
    for folder in (firm_notes.root, firm_notes.keys):
        for p in folder.rglob("*"):
            assert (
                not p.is_file()
                or p.name == "in-use"
                or not any(w in p.read_bytes() for w in ("彌償".encode(), b"indemnity", rb"\u5f4c\u511f"))
            ), p
    assert firm_notes.reconstruct(rec["hash"], "partner.ma")["pack"] == "the same"
    demo.audit(firm_notes, "partner.ma", rec["hash"])
    assert "practice pack: still the same" in capsys.readouterr().out
    firm_notes.revoke("C-2023-017")
    assert firm_notes.reconstruct(rec["hash"], "partner.ma")["pack"] == "changed since"


def test_an_answer_is_withheld_when_its_item_goes_out_while_it_is_written(firm_notes):
    def write(q, hits, style):
        assert "重大不利變動" in style
        firm_notes.gate.add_conflict("C-2023-017", "M-2025-014")  # found at this moment
        return {"claims": []}

    firm_notes.generate = write
    with pytest.raises(PermissionError, match="withheld"):
        firm_notes.ask("edward.tam", "M-2025-014", "Is there a material adverse change?")


def test_a_withdrawal_that_was_cut_off_still_says_how_many_items_went_out(firm_notes, monkeypatch):
    monkeypatch.setattr(firm_notes.store, "erase", lambda m: (_ for _ in ()).throw(OSError("stopped")))
    with pytest.raises(OSError):
        firm_notes.revoke("C-2021-008")
    before = firm_notes.gate.withdrawn["C-2021-008"]["pack_items"]
    app = restart(firm_notes)
    assert before > 0 and f"- {before} item" in app.certificate("C-2021-008") and "C-2021-008" not in app.store.matters()

"""Tests for legal_ai/audit.py: the log, who may open a record, and what it says after a withdrawal."""

import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from helpers import BUNDLE, CAP_Q, LAW, Q, Stop, honest, restart

import demo
from demo import quote_only
from legal_ai.app import App
from legal_ai.audit import sha
from legal_ai.ingest import make_authority_chunks, make_chunks, norm
from legal_ai.retrieve import HashEmbedder
from legal_ai.seed import load_core


# ---- partners --------------------------------------------------------------------------------------------------------
def test_only_risk_partner_and_the_partner_of_the_team_open_an_audit_record(two):
    code = two.ask("alice", "m_acme", Q)["audit_hash"]
    other = two.ask("bob", "m_beta", "delivery")["audit_hash"]
    two.move_team("carl", "dr")
    moved = two.audit.records()[-1]["hash"]
    for withdraw in (False, True, False):
        if withdraw:
            two.revoke("m_acme")
        for user in ("risk.partner", "partner.ma"):
            assert two.reconstruct(code, user)["user"] == "alice"
        said = set()
        for user, c in (
            ("alice", code),
            ("partner.dr", code),
            ("partner.emp", code),
            (None, code),
            ("nobody", code),
            ("partner.ma", other),
            ("partner.ma", moved),
            ("partner.ma", "ffff"),
        ):
            with pytest.raises(PermissionError) as e:
                two.reconstruct(c, user)
            said.add(str(e.value).replace(str(user), "X"))
            assert two.audit.records()[-1]["outcome"] == "audit_refused"
        assert len(said) == 1  # also for a record that does not exist
        two = restart(two)
    assert two.reconstruct(moved, "risk.partner")["outcome"] == "moved"
    with pytest.raises(ValueError):
        two.gate.add_user("partner.ma", "ma")  # a role is not a lawyer of the dataset


def test_the_log_names_who_recorded_a_change(two):
    by = {"by": "risk.partner"}
    two.add_conflict("m_acme", "m_new", **by)
    two.decide("risk.partner", "alice", "m_acme")
    two.move_team("dora", "dr", **by)
    two.add_matter("m_dr", "dr", make_chunks("m_dr", "d", "Some words here."))
    two.grant("dora", "m_dr", **by)
    with pytest.raises(PermissionError):
        two.grant("carl", "m_new", **by)
    two.revoke("m_new", **by)
    two.offboard("carl", **by)
    found = {r["outcome"]: r.get("by") for r in two.audit.records()}
    assert {k: found[k] for k in ("conflict", "decided", "moved", "granted", "grant_refused", "revoked", "left_firm")} == dict.fromkeys(
        ("conflict", "decided", "moved", "granted", "grant_refused", "revoked", "left_firm"), "risk.partner"
    )
    assert "risk.partner" in two.certificate("m_new") and "Nothing of this matter was found" in two.certificate("m_new")


def test_who_recorded_a_withdrawal_is_known_after_a_stop(two, monkeypatch):
    monkeypatch.setattr(two.store, "erase", lambda *a: (_ for _ in ()).throw(Stop()))
    with pytest.raises(Stop):
        two.revoke("m_new", by="risk.partner")
    app = restart(two)
    assert app.audit.records()[-1]["by"] == "risk.partner" and "risk.partner" in app.certificate("m_new")


def test_who_and_log_show_only_what_this_user_may_know(two, capsys):
    two.add_matter("m_side", "dr", make_chunks("m_side", "d", "Some words here."))
    two.add_conflict("m_acme", "m_side")
    two.ask("alice", "m_acme", Q)
    two.ask("bob", "m_beta", "delivery")  # bob works on the other side of her matter
    two.move_team("carl", "dr")
    two.offboard("dora")
    d = demo.Demo(two)

    def out(line):
        capsys.readouterr()
        d.do(line)
        return capsys.readouterr().out

    def lines(text):
        return [x.split() for x in text.splitlines() if "log unbroken" not in x]

    d.do("/as alice m_acme")
    assert [x[0] for x in lines(out("/who"))] == ["alice"] and {x[2] for x in lines(out("/log"))} == {"alice"}
    d.do("/as partner.ma")
    assert {x[0] for x in lines(out("/who"))} == {u for u, w in two.gate.users.items() if w["team"] == "ma"}
    said = out("/log")
    assert "alice m_acme" in said and "conflict" in said and "bob" not in said and "carl" not in said  # he is in dr now
    d.do("/as partner.dr")
    assert (
        {x[0] for x in lines(out("/who"))} == {"bob", "carl"}
        and "bob m_beta" in out("/log")
        and "alice" not in out("/log")
        and "moved           carl" in out("/log")
    )
    d.do("/as risk.partner")
    assert {x[0] for x in lines(out("/who"))} == set(two.gate.users) and all(x in out("/log") for x in ("alice", "bob", "carl", "dora"))
    for nobody in ("system", "unknown", "dora", "mallory"):  # names that stand in the log, or once stood here
        d.do(f"/as {nobody} m_acme")
        assert not lines(out("/who")) and not lines(out("/log"))
    d.sign_out("mallory")
    assert "Nobody is signed in" in out("/who") and "Nobody is signed in" in out("/log")


# ---- erasure and audit (R2, R4) --------------------------------------------------------------------------------------
def test_log_holds_no_client_text_or_file_names(world):
    world.add_matter(
        "m_x", "ma", make_chunks("m_x", "Lau_v_Lantern_Bay", "The warranty covers litigation costs in full.", doc_title="Lau v Lantern")
    )
    world.gate.grant("alice", "m_x")
    world.ask("alice", "m_x", Q)
    log = Path(world.audit.path).read_text()
    assert "Lantern" not in log and "warranty" not in log


def test_audit_tamper_and_truncation_detected(world):
    world.ask("alice", "m_acme", Q)
    world.ask("alice", "m_acme", Q)
    p = Path(world.audit.path)
    good = p.read_text()
    assert world.audit.verify()
    p.write_text(good.replace('"answered"', '"refused"', 1))
    assert not world.audit.verify()
    p.write_text("\n".join(good.splitlines()[:-1]) + "\n")
    assert not world.audit.verify()


def test_audit_chain_survives_concurrent_requests(world):
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda _: world.ask("alice", "m_acme", Q), range(60)))
    assert world.audit.verify() and len(world.audit.records()) == 60


def test_audit_state_changes_when_the_law_text_changes(world, tmp_path):
    a = world.ask("alice", "m_acme", Q)["audit_hash"]
    other = App(tmp_path / "run_b", tmp_path / "keys_b", HashEmbedder(), honest)
    other.add_authority(make_authority_chunks("cap71_en", LAW.replace("insurance", "carriage")))
    other._law_index()
    assert world.reconstruct(a, "risk.partner")["state"]["law"] != other._law_sha


# ---- the audit record after a withdrawal -----------------------------------------------------------------------------
def test_partner_sees_document_clause_and_date_after_withdrawal(asked, small):
    app, code = asked
    before = app.reconstruct(code, "partner.ma")
    app.revoke("M-2025-014")
    app = restart(app)
    app.add_authority(make_authority_chunks("cap71_en", LAW))
    load_core(app, small)
    r = app.reconstruct(code, "partner.ma")
    assert (r["user"], r["matter"], r["outcome"], r["chain_valid"], r["matter_revoked"]) == (
        "amy.wong",
        "M-2025-014",
        "answered",
        True,
        True,
    )
    assert abs(r["ts"] - time.time()) < 600 and r["ts"] == before["ts"]
    (cited,) = [s for s in r["sources"] if s["cited"]]
    assert (cited["document"], cited["clause"], cited["version"], cited["check"]) == (2, "9.2", "2025-04-21", "erased") and len(
        cited["fp"]
    ) == 64
    state = r["state"]
    assert (
        state["model"] == "some-model"
        and state["prompt"]
        and len(state["index"]) == len(state["law"]) == 64
        and "pdfplumber" in state["reader"]
    )
    law = [s for s in r["sources"] if s["kind"] == "authority"]
    assert law and all(s["check"] == "text unchanged" and s["name"].startswith("PUBLIC-cap71_en") for s in law)  # the law is still here
    assert [{k: v for k, v in s.items() if k not in ("check", "name")} for s in r["sources"]] == [
        {k: v for k, v in s.items() if k not in ("check", "name")} for s in before["sources"]
    ]
    names = {s.get("name") for s in before["sources"] if s["kind"] == "matter"}
    assert "spa_draft_v2_txt" in names and not any(s.get("name") for s in r["sources"] if s["kind"] == "matter")


def test_the_log_holds_no_text_no_file_name_and_no_plain_hash(asked, small):
    app, code = asked
    chunks = app.store.load("M-2025-014")["chunks"]
    app.check("amy.wong", "M-2025-014", "The cap is 10%.", "is capped at ten per cent (10%)")
    app.open_sealed("partner.ma", code)
    for step in (lambda: None, lambda: app.revoke("M-2025-014")):
        step()
        log = app.audit.path.read_text(encoding="utf-8")
        for c in chunks:
            body = c["parent"][len(c["label"]) :]
            for word in (
                c["doc"],
                c["doc"].rpartition("_")[0],
                c["id"],
                body[:30],
                body[-30:],
                *(sha(t) for t in (c["parent"], body, norm(body), c["text"], c["id"], c["doc"])),
                sha(c["id"])[:24],
            ):
                assert word not in log, word
        assert CAP_Q not in log and sha(CAP_Q) not in log and "indemnity" not in log


def test_the_question_and_the_clause_have_a_keyed_fingerprint(asked, small, tmp_path):
    app, code = asked
    app.ask("amy.wong", "M-2025-014", CAP_Q)
    other = App(tmp_path / "run2", tmp_path / "keys2", HashEmbedder(), quote_only)
    load_core(other, small)
    other.ask("amy.wong", "M-2025-014", CAP_Q)
    a, b, c = (r for x in (app, other) for r in x.audit.records() if "q" in r)

    def clause(r):
        return next(s["fp"] for s in r["sources"] if s["cited"])

    assert a["q"] == b["q"] != c["q"] and clause(a) == clause(b) != clause(c)  # another key gives another fingerprint
    assert restart(app).key_folder.fingerprint("question", CAP_Q) == a["q"]
    assert app.key_folder.fingerprint("answer", CAP_Q) != a["q"]


def test_the_question_and_answer_are_sealed_until_the_withdrawal(asked, small, tmp_path):
    app, code = asked
    app = restart(app)
    load_core(app, small)
    sealed = app.open_sealed("partner.ma", code)
    assert sealed["question"] == CAP_Q and "10%" in sealed["answer"][0]["quote"]
    assert app.audit.records()[-1]["outcome"] == "opened" and app.audit.records()[-1]["user"] == "partner.ma"
    for user in ("carol.cheng", "amy.wong", "partner.dr", "risk.partner"):
        with pytest.raises(PermissionError):
            app.open_sealed(user, code)
    assert not any(CAP_Q.encode() in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and p.name != "in-use")
    assert not [
        s for s in app.reconstruct(code, "risk.partner")["sources"] if s["kind"] == "matter" and "name" in s
    ]  # nor the names of the papers
    app.backup(tmp_path / "copy")
    app.revoke("M-2025-014")
    assert "1 sealed question" in app.certificate("M-2025-014") and not list(app.store.data.glob("M-2025-014*"))
    for user in ("amy.wong", "partner.ma", "risk.partner"):
        with pytest.raises(PermissionError):
            app.open_sealed(user, code)


def test_a_half_written_sealed_question_does_not_spoil_the_next_one(asked):
    app, code = asked
    f = next(app.store.data.glob("M-2025-014.asked*"))
    f.write_bytes(f.read_bytes() + b"gAAAAhalf a li")
    new = app.ask("amy.wong", "M-2025-014", "What does the memo say about staff?")["audit_hash"]
    assert app.open_sealed("partner.ma", code)["question"] == CAP_Q and "staff" in app.open_sealed("partner.ma", new)["question"]


@pytest.mark.parametrize("withdrawn", [False, True])
def test_the_file_of_the_firm_is_compared_with_the_fingerprint(asked, small, withdrawn):
    app, code = asked
    draft = (BUNDLE.parent / "M-2025-014/spa_draft_v2.txt").read_text(encoding="utf-8")
    if withdrawn:
        app.revoke("M-2025-014")
        app = restart(app)
        load_core(app, small)
    same = app.compare("partner.ma", code, draft)
    assert (
        same["match"]
        and same["same_reader"]
        and same["documents"][0]["document"] == 2
        and "clause 9.2" in same["documents"][0]["same"]
        and not same["documents"][0]["different"]
    )
    assert app.compare("partner.ma", code, draft.replace(" ", "  ").replace("\n", "\r\n"))["match"]  # other line ends are the same text
    assert "ten per cent (10%)" in draft
    changed = app.compare("partner.ma", code, draft.replace("ten per cent (10%)", "ten per cent (11%)"))
    assert not changed["match"] and "clause 9.2" in changed["documents"][0]["different"]
    assert app.compare("partner.ma", code, "A letter about something else.") == {"match": False, "same_reader": True, "documents": []}
    log = app.audit.records()[-4:]
    assert [(r["outcome"], r["match"], r["user"]) for r in log] == [
        ("compared", m, "partner.ma") for m in (True, True, False, False)
    ] and app.audit.verify()
    for user in ("carol.cheng", "amy.wong", "partner.dr", "nobody"):
        with pytest.raises(PermissionError):
            app.compare(user, code, draft)


def test_a_paper_keeps_its_number(world):
    def paper(name, text="The warranty covers litigation costs."):
        return make_chunks("m_acme", name, text)

    def number():
        return {p["doc"]: p["number"] for p in world.papers("alice", "m_acme")}

    assert number() == {"spa": 1, "spa_zh": 2, "disc": 3, "draft": 4}
    world.add_matter("m_acme", "ma", paper("new") + paper("spa_zh"))  # a file is added in front, and the others are gone
    assert number() == {"new": 5, "spa_zh": 2}
    world.add_matter("m_acme", "ma", paper("newer") + paper("draft"))
    assert number() == {"newer": 6, "draft": 4}  # a number is never given to another paper


def make_chain_again(path, change):
    """What an attacker can do without the key folder: change the records and calculate every hash again."""
    prev, out = "0" * 64, []
    for i, rec in enumerate(json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()):
        rec = {**change(i, rec), "prev": prev}
        rec["hash"] = prev = sha(json.dumps({k: v for k, v in rec.items() if k not in ("hash", "sig")}, sort_keys=True, ensure_ascii=False))
        out.append(json.dumps(rec, ensure_ascii=False))
    path.write_bytes(("\n".join(out) + "\n").encode())


# ---- the log after a restart (R4) ------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "how,missing,changed",
    [("cut", 3, 0), ("rewritten", 0, 5), ("deleted", 8, 0), ("middle", 2, 0), ("cut inside a line", 3, 0), ("swapped", 0, 1)],
)
def test_cut_or_rewritten_log_is_noticed_after_a_restart(firm, how, missing, changed):
    for _ in range(7):
        firm.ask("alice", "m_acme", Q)
    p = firm.audit.path
    lines = p.read_bytes().splitlines(keepends=True)
    assert len(lines) == 8 and firm.audit.verify()  # with the style note
    firm.close()
    if how == "rewritten":
        make_chain_again(p, lambda i, r: {**r, "user": "nobody"} if i == 3 else r)
    elif how == "deleted":
        p.unlink()
    else:
        p.write_bytes(
            b"".join(
                {
                    "cut": lines[:-3],
                    "middle": lines[:2] + lines[4:],
                    "cut inside a line": lines[:-3] + [lines[-3][:40]],
                    "swapped": [lines[1], lines[0], *lines[2:]],
                }[how]
            )
        )
    app = restart(firm)
    for _ in range(3):  # it stays, after new records and more restarts
        assert not app.audit.verify() and (app.audit.damage["missing"], app.audit.damage["changed"]) == (missing, changed)
        code = app.ask("alice", "m_acme", Q)["audit_hash"]
        assert not app.reconstruct(code, "risk.partner")["chain_valid"] and not app.audit.verify()
        app = restart(app)
    assert [(r["missing"], r["changed"]) for r in app.audit.records() if r["outcome"] == "log_damaged"] == [(missing, changed)]  # once
    if how == "cut":
        p.write_bytes(b"".join(lines[:5] + p.read_bytes().splitlines(keepends=True)[5:-1]))  # a second cut adds up
        app = restart(app)
        assert app.audit.damage["missing"] == 4
        p.write_bytes(b"".join(lines) + b"".join(p.read_bytes().splitlines(keepends=True)[5:]))  # and putting lines back does not hide it
        assert not restart(app).audit.verify()


def test_a_log_from_another_folder_does_not_replace_the_main_log(firm, tmp_path):
    firm.ask("alice", "m_acme", Q)
    firm.backup(tmp_path / "copy")
    firm.close()
    copy = App(tmp_path / "copy", firm.keys, HashEmbedder(), honest)
    for _ in range(4):
        copy.ask("alice", "m_acme", Q)
    copy.close()
    shutil.copy(tmp_path / "copy/audit.jsonl", firm.audit.path)  # every record in it has a real signature
    assert not restart(firm).audit.verify()


def test_a_stop_between_the_record_and_its_number_is_no_attack(firm, monkeypatch):
    firm.ask("alice", "m_acme", Q)
    with monkeypatch.context() as m:
        m.setattr(firm.key_folder, "save_log_end", lambda *a: (_ for _ in ()).throw(Stop()))
        with pytest.raises(Stop):
            firm.ask("alice", "m_acme", Q)
    records = len(firm.audit.records())
    app = restart(firm)
    assert (
        app.audit.verify() and not app.audit.damage and "stopped" in " ".join(app.audit.notes) and len(app.audit.records()) == records == 3
    )
    app.ask("alice", "m_acme", Q)
    app = restart(app)
    assert app.audit.verify() and not app.audit.notes  # said once


@pytest.mark.parametrize("half", [b'{"n": 3, "ts": 17', '{"user": "\u9673'.encode()[:-1], b"\0" * 50])
def test_half_a_line_after_a_power_cut_is_no_attack(firm, half):
    firm.ask("alice", "m_acme", Q)
    firm.close()
    with firm.audit.path.open("ab") as f:
        f.write(half)
    app = restart(firm)
    assert app.audit.verify() and not app.audit.damage and "half" in " ".join(app.audit.notes)
    app.ask("alice", "m_acme", Q)
    app = restart(app)
    assert app.audit.verify() and not app.audit.notes and len(app.audit.records()) == 3


def test_a_whole_record_without_its_line_break_is_kept(firm):
    firm.ask("alice", "m_acme", Q)
    firm.close()
    p = firm.audit.path
    p.write_bytes(p.read_bytes().rstrip())
    app = restart(firm)
    app.ask("alice", "m_acme", Q)
    assert restart(app).audit.verify() and len(app.audit.records()) == 3


def test_a_backup_in_its_own_folder_is_no_attack_and_the_main_log_still_passes(firm, tmp_path):
    firm.ask("alice", "m_acme", Q)
    firm.backup(tmp_path / "copy")
    firm.ask("alice", "m_acme", Q)
    firm.close()
    shutil.copytree(tmp_path / "copy", tmp_path / "moved")
    for place, said in (("copy", "backup"), ("moved", "cannot be checked")):  # the second one was copied by hand
        app = App(tmp_path / place, firm.keys, HashEmbedder(), honest)
        assert app.audit.verify() and not app.audit.damage and said in " ".join(app.audit.notes), place
        app.ask("alice", "m_acme", Q)
        app = restart(app)
        assert app.audit.verify() and not app.audit.damage, place
        app.close()
    main = restart(firm)
    assert main.audit.verify() and not main.audit.damage and not main.audit.notes
    main.close()
    p = tmp_path / "copy/audit.jsonl"
    p.write_bytes(b"".join(p.read_bytes().splitlines(keepends=True)[:-1]))
    assert App(tmp_path / "copy", firm.keys, HashEmbedder(), honest).audit.damage["missing"] == 1  # a backup has its own end


def test_the_log_still_passes_after_a_withdrawal_and_a_restart(firm):
    firm.ask("alice", "m_acme", Q)
    firm.revoke("m_acme")
    app = restart(firm)
    assert app.audit.verify() and not app.audit.damage and not app.audit.notes and app.audit.records()[-1]["outcome"] == "revoked"


def test_a_full_disk_does_not_leave_half_a_record(firm, monkeypatch):
    firm.ask("alice", "m_acme", Q)
    with monkeypatch.context() as m:
        m.setattr(os, "fsync", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
        with pytest.raises(OSError):
            firm.audit.append(user="x", matter=None, outcome="test")
    firm.ask("alice", "m_acme", Q)
    assert firm.audit.verify() and restart(firm).audit.verify()

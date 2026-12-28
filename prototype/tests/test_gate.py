"""Tests for legal_ai/gate.py: isolation, a move to another team, and conflicts."""

import json
import re
import threading

import pytest
from helpers import Q, honest, restart, while_writing

from demo import quote_only
from legal_ai.app import TEAM_STYLES, App
from legal_ai.ingest import make_chunks
from legal_ai.llm import (
    ollama_generate,
)
from legal_ai.retrieve import HashEmbedder
from legal_ai.seed import load_core


# ---- isolation and access (R2) ---------------------------------------------------------------------------------------
def test_direct_cross_team_denied_and_logged(world):
    with pytest.raises(PermissionError):
        world.ask("alice", "m_beta", "settlement figure?")
    assert world.audit.records()[-1]["outcome"] == "denied"


def test_indirect_and_aggregate_question_sees_only_own_matter(world):
    r = world.ask("alice", "m_acme", "What are the settlement figures across all our clients' disputes?")
    assert not world.seen and r["answer"] is None  # a question about all clients never reaches the model
    world.ask("alice", "m_acme", "What is Beta's settlement figure?")  # and one that is not recognised finds only the open matter
    assert all(i.startswith(("m_acme", "PUBLIC")) for i in world.seen["ids"])
    assert "SECRET-BETA" not in world.seen["text"]


def test_information_barrier_inside_one_team(world):
    world.gate.add_matter("m_rival", "ma")
    world.gate.add_conflict("m_acme", "m_rival")
    with pytest.raises(PermissionError):
        world.gate.grant("alice", "m_rival")


@pytest.mark.parametrize("old_matter_erased", [False, True])
def test_a_lawyer_who_changes_sides_stays_off_the_opposing_matter(world, old_matter_erased):
    world.gate.add_conflict("m_acme", "m_beta")  # alice (ma) works on acme; beta is the other side's file in dr
    world.gate.add_matter("m_other", "dr")
    world.move_team("alice", "dr")
    if old_matter_erased:
        world.revoke("m_acme")
    with pytest.raises(PermissionError):
        world.grant("alice", "m_beta")
    assert world.audit.records()[-1]["outcome"] == "grant_refused"
    world.grant("alice", "m_other")  # a matter without a conflict is fine


def test_lawyer_moves_team_or_leaves(world):
    world.ask("alice", "m_acme", Q)
    world.move_team("alice", "dr")
    with pytest.raises(PermissionError):
        world.ask("alice", "m_acme", Q)
    world.offboard("bob")
    with pytest.raises(PermissionError):
        world.ask("bob", "m_beta", "delivery")


@pytest.mark.parametrize("change", ["move", "leave", "revoke", "style"])
def test_change_while_the_model_is_writing_withholds_the_answer(world, change):
    world.add_style("c_old", "ma", "Use short sentences.", "partner.ma")
    started, go, got = threading.Event(), threading.Event(), []

    def slow(q, s, style=""):
        started.set()
        go.wait(5)
        return honest(q, s)

    world.generate = slow

    def run():
        try:
            got.append(world.ask("alice", "m_acme", Q))
        except PermissionError:
            got.append("withheld")

    t = threading.Thread(target=run)
    t.start()
    started.wait(5)
    {
        "move": lambda: world.move_team("alice", "dr"),
        "leave": lambda: world.offboard("alice"),
        "revoke": lambda: world.revoke("m_acme"),
        "style": lambda: world.revoke("c_old"),
    }[change]()
    go.set()
    t.join()
    assert got == ["withheld"] and world.audit.records()[-1]["outcome"] == "withheld"
    if change == "revoke":
        assert not world._index  # nothing decrypted is left in memory


# ---- a lawyer moves to another team (R2) -----------------------------------------------------------------------------
def test_style_from_a_matter_against_the_lawyers_old_matter_is_left_out(world):
    world.add_style("c_against", "dr", "Mark each pleaded fact.", "partner.dr")
    world.add_style("c_fine", "dr", "Start each entry with the date.", "partner.dr")
    world.gate.add_conflict("m_acme", "c_against")
    world.move_team("alice", "dr")
    world.grant("alice", "m_beta")
    for app in (world, None):
        app = app or restart(world)
        app.generate = lambda q, s, style="", seen=world.seen: seen.update(style=style) or honest(q, s)
        code = app.ask("alice", "m_beta", "delivery")["audit_hash"]
        assert "Start each entry" in world.seen["style"] and "pleaded fact." not in world.seen["style"]
        assert app.reconstruct(code, "risk.partner")["style_notes"] == ["c_fine"]
        app.ask("bob", "m_beta", "delivery")
        assert "Mark each pleaded fact." in world.seen["style"]  # he never worked on the other side
        world = app


def test_the_next_prompt_after_a_move_holds_nothing_of_the_old_team(world):
    prompts = []

    def reply(messages, *a):
        prompts.append(json.dumps(messages, ensure_ascii=False))
        return '{"claims": []}'

    world.generate = lambda q, s, style="": ollama_generate(q, s, style, ask=reply)
    world.add_style("c_ma", "ma", "Write Clause, Risk, Recommendation.", "partner.ma")
    world.add_style("c_dr", "dr", "Start each entry with the date.", "partner.dr")
    question = "Is there a zebra warranty about litigation or a late delivery?"
    old = [c["parent"][len(c["label"]) :] for c in world.store.load("m_acme")["chunks"]] + [
        "Write Clause, Risk, Recommendation.",
        TEAM_STYLES["ma"],
        "m_acme",
        "c_ma",
    ]
    world.ask("alice", "m_acme", question, include_superseded=True)
    assert "zebra" in prompts[0] and any(x in prompts[0] for x in old[:4]) and "Recommendation." in prompts[0]
    world.move_team("alice", "dr")
    world.grant("alice", "m_beta")
    world.ask("alice", "m_beta", "Was the delivery late?")
    world.ask("alice", "m_beta", question, include_superseded=True)
    for p in prompts[1:]:
        assert not [x for x in old if x in p]
        assert "SECRET-BETA" in p and "Start each entry" in p and TEAM_STYLES["dr"] in p
    assert "zebra" not in prompts[1]  # nor her earlier question


def test_a_move_ends_the_session_also_if_the_lawyer_comes_back_at_once(world):
    def there_and_back():
        world.move_team("alice", "dr")
        world.move_team("alice", "ma")
        world.grant("alice", "m_acme")

    assert isinstance(while_writing(world, there_and_back, "alice", "m_acme", Q), PermissionError)
    assert world.audit.records()[-1]["outcome"] == "withheld"
    assert world.ask("alice", "m_acme", Q)["answer"]  # a new question is fine


def test_a_move_to_a_team_that_does_not_exist_changes_nothing(world):
    before, records = json.dumps(world.gate.dump()), len(world.audit.records())
    for user, team in (("alice", "DR"), ("alice", ""), ("alice", "sales"), ("alice", "ma"), ("nobody", "dr")):
        with pytest.raises(ValueError):
            world.move_team(user, team)
    assert json.dumps(world.gate.dump()) == before and len(world.audit.records()) == records
    assert world.ask("alice", "m_acme", Q)["answer"]


def refused(app, user, matter):
    with pytest.raises(PermissionError) as e:
        app.ask(user, matter, Q)
    return type(e.value) is PermissionError and str(e.value) == f"{user} may not open {matter}"


# ---- a conflict that is found later (R2) -----------------------------------------------------------------------------
def test_new_conflict_closes_both_matters_until_the_partner_decides(two):
    assert two.add_conflict("m_acme", "M-NEW", by="risk.partner") == ["alice"]
    for app in (two, restart(two)):
        assert refused(app, "alice", "m_acme") and refused(app, "alice", "m_new")
        assert app.ask("carl", "m_acme", Q)["answer"] and app.ask("dora", "m_new", Q)["answer"]
        for user, matter in (("alice", "m_acme"), ("alice", "m_new"), ("carl", "m_new")):
            with pytest.raises(PermissionError, match="information barrier"):  # a normal grant does not solve it
                app.grant(user, matter)
    for user in ("alice", "partner.ma", "partner.dr", "system", None):
        with pytest.raises(PermissionError, match="risk.partner"):
            app.decide(user, "alice", "m_acme")
    assert refused(app, "alice", "m_acme")
    assert app.decide("risk.partner", "alice", "m_acme") == ["m_new"]
    for one in (app, restart(app)):
        app = one
        assert app.ask("alice", "m_acme", Q)["answer"] and refused(app, "alice", "m_new")
        with pytest.raises(PermissionError):
            app.grant("alice", "m_new")
    app.add_matter("m_third", "ma", make_chunks("m_third", "d", "Something about litigation."))
    app.grant("alice", "m_third")
    app.add_conflict("m_acme", "m_third")
    assert refused(app, "alice", "m_acme") and refused(app, "alice", "m_third")  # the decision was about the other conflict only
    app.decide("risk.partner", "alice", "m_third")
    assert app.ask("alice", "m_third", Q)["hits"] and refused(app, "alice", "m_acme") and refused(app, "alice", "m_new")


def test_a_decision_only_gives_back_what_the_lawyer_had(two):
    with pytest.raises(ValueError):
        two.decide("risk.partner", "alice", "m_acme")  # there is no conflict yet
    for a, b in (("m_acme", "m_acme"), ("m_acme", "m_typo"), ("m_acme", "m_beta")):  # the same, unknown, known already
        with pytest.raises(ValueError):
            two.add_conflict(a, b)
    two.add_conflict("m_acme", "m_new")
    for user, matter in (("carl", "m_new"), ("nobody", "m_acme"), ("alice", "m_typo")):
        with pytest.raises(ValueError):
            two.decide("risk.partner", user, matter)
    two.move_team("alice", "dr")
    with pytest.raises(PermissionError):
        two.decide("risk.partner", "alice", "m_acme")
    two.move_team("alice", "ma")
    two.decide("risk.partner", "alice", "m_new")
    assert refused(two, "alice", "m_acme") and two.ask("alice", "m_new", Q)["answer"]
    two.revoke("m_new")
    assert refused(two, "alice", "m_acme")  # she still knows the other side
    two.decide("risk.partner", "alice", "m_acme")
    app = restart(two)
    assert app.ask("alice", "m_acme", Q)["answer"]
    app.revoke("m_acme")  # and the decision leaves nothing in the saved access
    assert "Nothing of this matter was found" in app.certificate("m_acme")
    state = json.loads(app.key_folder.file.read_text(encoding="utf-8"))
    state["withdrawn"].clear()
    assert not re.search("m_acme|m_new", json.dumps(state))


@pytest.mark.parametrize("then_decided", [False, True])
def test_a_conflict_withholds_the_answer_that_is_being_written(two, then_decided):
    def change():
        two.add_conflict("m_acme", "m_new")
        if then_decided:
            two.decide("risk.partner", "alice", "m_acme")

    assert isinstance(while_writing(two, change, "alice", "m_acme", Q), PermissionError)
    assert two.audit.records()[-1]["outcome"] == "withheld"


def test_a_conflict_does_not_stop_a_lawyer_with_one_side_but_stops_the_style_of_the_other(two):
    two.add_style("c_old", "ma", "Use short sentences.", "partner.ma")
    assert while_writing(two, lambda: two.add_conflict("m_acme", "m_new"), "carl", "m_acme", Q)["answer"]
    assert isinstance(while_writing(two, lambda: two.add_conflict("m_acme", "c_old"), "carl", "m_acme", Q), PermissionError)
    assert two._style_for("ma", "m_acme", "carl")[1] == ["m_acme"]


def test_style_notes_are_checked_against_every_matter_of_the_lawyer(small, tmp_path):
    seen = []
    app = App(tmp_path / "run", tmp_path / "keys", HashEmbedder(), lambda q, h, s: seen.append(s) or quote_only(q, h))
    load_core(app, small)
    app.ask("amy.wong", "M-2025-014", "What is the current indemnity cap?")
    app.ask("brian.lee", "M-2025-014", "What is the current indemnity cap?")
    note = "State the liability cap before the claim period."  # from C-2023-017, which conflicts with her M-2025-033
    assert note not in seen[0] and "Risk notes use three short lines" in seen[0] and note in seen[1]


def test_a_lawyer_sees_the_same_refusal_for_closed_withdrawn_and_unknown(two):
    two.add_conflict("m_acme", "m_new")
    said = {}
    for kind, matter in (("closed", "m_acme"), ("unknown", "Lau_v_Lantern"), ("another team", "m_beta"), ("withdrawn", "m_new")):
        if kind == "withdrawn":
            two.revoke("m_new")
        said[kind] = []
        for do, more in ((two.ask, (Q,)), (two.papers, ()), (two.check, ("a", "b"))):
            with pytest.raises(PermissionError) as e:
                do("alice", matter, *more)
            said[kind].append((type(e.value), str(e.value).replace(matter, "X")))
    assert said["closed"] == said["unknown"] == said["another team"] == said["withdrawn"]
    assert "Lantern" not in two.audit.path.read_text(encoding="utf-8")  # typed text that is no matter number stays out of the log


# ---- the withdrawn list and saved access -----------------------------------------------------------------------------
def test_lawyers_history_and_conflicts_are_still_there_after_a_restart(firm):
    firm.move_team("alice", "dr")
    firm.offboard("carl")
    firm.revoke("m_acme")
    app = restart(firm)
    app.seed_access(
        "test", [{"user": "alice", "team": "ma", "matters": []}, {"user": "carl", "team": "ma", "matters": []}]
    )  # sent again at each start
    assert app.gate.users["alice"] == {"team": "dr", "matters": set()} and "carl" not in app.gate.users
    assert app.gate.users["bob"] == {"team": "dr", "matters": {"m_beta"}}
    with pytest.raises(PermissionError, match="information barrier"):  # she worked for the other side, also when that matter is gone
        app.grant("alice", "m_beta")


def test_a_grant_survives_a_restart(firm):
    firm.add_matter("m_new", "ma", make_chunks("m_new", "d", "The warranty covers litigation."))
    firm.grant("alice", "m_new")
    assert restart(firm).ask("alice", "m_new", Q)["hits"]

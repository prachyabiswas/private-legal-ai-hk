"""Tests for legal_ai/crypto_store.py: the run folder, the key folder, backups and the master key."""

import os
import shutil

import pytest
from cryptography.fernet import Fernet, InvalidToken
from helpers import ACME_EN, REPO, Q, Stop, Vectors, honest, leftovers, restart

from legal_ai.app import App
from legal_ai.crypto_store import FolderInUse, OldBackup, UnfinishedElsewhere, UnsafeFolder
from legal_ai.gate import Withdrawn
from legal_ai.ingest import make_chunks
from legal_ai.retrieve import HashEmbedder
from legal_ai.seed import DiskCache


# ---- run folder and key folder ---------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "run,keys",
    [
        (REPO / "prototype/run", "keys"),
        ("run", REPO / "keys"),
        (REPO, "keys"),  # inside this repo
        ("OneDrive/run", "keys"),
        ("run", "OneDrive - Some Firm/keys"),
        ("run", "ONEDRIVE/deep/keys"),  # by its name
        ("synced/run", "keys"),
        ("run", "synced"),
        ("run", "other/../synced/keys"),  # by the setting of OneDrive
        ("run", "run/keys"),
        ("keys/run", "keys"),
        ("run", "run"),  # keys and data must be apart
    ],
)
def test_run_folder_in_a_synced_folder_is_refused(tmp_path, monkeypatch, run, keys):
    monkeypatch.setenv("OneDriveCommercial", str(tmp_path / "synced"))
    before = sorted(REPO.glob("*")), sorted(tmp_path.rglob("*"))
    with pytest.raises(UnsafeFolder) as e:
        App(tmp_path / run, tmp_path / keys, HashEmbedder(), honest)
    assert "legal-ai-" in str(e.value)  # names a safe folder
    assert before == (sorted(REPO.glob("*")), sorted(tmp_path.rglob("*")))  # nothing was made there


def test_keys_are_in_their_own_folder(world, tmp_path):
    run, keys = ({p.name for p in (tmp_path / f).rglob("*") if p.is_file()} for f in ("run", "keys"))
    assert any(n.endswith(".key") for n in keys) and not any(n.endswith(".key") for n in run)
    assert "m_acme.enc" in run and not any(n.endswith(".enc") for n in keys)


# ---- erasure and audit (R2, R4) --------------------------------------------------------------------------------------
def test_backup_copy_is_unreadable_after_key_erase(world, tmp_path):
    backup = tmp_path / "backup.enc"
    backup.write_bytes((world.store.data / "m_acme.enc").read_bytes())
    world.revoke("m_acme")
    assert b"Acme" not in backup.read_bytes()
    with pytest.raises(KeyError):
        world.store._fernet("m_acme")


# ---- the withdrawn list and saved access -----------------------------------------------------------------------------
def test_two_programs_cannot_use_one_key_folder(world, tmp_path):
    with pytest.raises(FolderInUse):  # the second one would save its older list over the first one
        App(tmp_path / "run2", tmp_path / "keys", HashEmbedder(), honest)
    world.close()
    App(tmp_path / "run2", tmp_path / "keys", HashEmbedder(), honest)


def masters(folder):
    return {p.name: p.read_bytes() for p in folder.glob("master-*.key")}


# ---- backups and the master key --------------------------------------------------------------------------------------
def test_backup_from_before_the_withdrawal_does_not_open(firm, tmp_path):
    firm.backup(tmp_path / "before")
    old = masters(firm.keys)
    firm.ask("alice", "m_acme", Q)
    firm.revoke("m_acme")
    now = masters(firm.keys)
    assert len(old) == len(now) == 1 and not old.items() & now.items()
    locked = (tmp_path / "before/matter-keys.enc").read_bytes()
    assert b"m_acme" in Fernet(*old.values()).decrypt(locked)  # with the old master key everything would open ...
    with pytest.raises(InvalidToken):
        Fernet(*now.values()).decrypt(locked)  # ... and that key is gone
    assert not any(
        k in p.read_bytes() for k in old.values() for p in tmp_path.rglob("*") if p.is_file() and p.stat().st_size and p.name != "in-use"
    )
    firm.close()
    with pytest.raises(OldBackup, match="before the last withdrawal"):
        App(tmp_path / "before", firm.keys, HashEmbedder(), honest)
    assert masters(firm.keys) == now and restart(firm).ask("bob", "m_beta", "delivery")["hits"]  # the try did no harm


def test_the_other_matters_are_restored_from_the_backup_made_after_the_withdrawal(firm, tmp_path):
    firm.add_style("c_dr", "dr", "Start each entry with the date.", "partner.dr")
    app = restart(firm, backups=tmp_path / "backups")
    app.revoke("m_acme")
    app.move_team("carl", "dr")
    (copy,) = (tmp_path / "backups").iterdir()
    assert app.last_backup == copy and not list(copy.rglob("*.key")) and not list(copy.rglob("*.part"))
    app.close()
    shutil.rmtree(app.root)  # the disk is lost
    app = App(copy, app.keys, HashEmbedder(), honest, backups=tmp_path / "backups")  # started where the backup lies
    assert app.ask("bob", "m_beta", "delivery")["hits"] and app._style_for("dr", "m_beta")[1] == ["c_dr"] and app.audit.verify()
    assert app.gate.users["carl"]["team"] == "dr"  # access comes from the key folder, not from the older backup
    with pytest.raises(PermissionError):
        app.ask("alice", "m_acme", Q)
    with pytest.raises(Withdrawn):
        app.add_matter("m_acme", "ma", make_chunks("m_acme", "spa", ACME_EN))
    app.revoke("m_beta")
    assert app.last_backup.parent == tmp_path / "backups" and app.last_backup != copy


def test_a_backup_never_goes_to_a_bad_place(firm, tmp_path):
    for bad in (REPO / "backup", tmp_path / "OneDrive/b", firm.root / "b", firm.keys / "b", firm.root, tmp_path):
        with pytest.raises(UnsafeFolder):
            firm.backup(bad)
    firm.close()
    for bad in (REPO / "backup", firm.root / "b", firm.keys / "b", firm.keys.parent):  # the folder of the automatic backups
        with pytest.raises(UnsafeFolder):
            App(firm.root, firm.keys, HashEmbedder(), honest, backups=bad)
    firm = restart(firm)
    (tmp_path / "full").mkdir()
    (tmp_path / "full/x").write_text("x")
    with pytest.raises(ValueError, match="empty"):
        firm.backup(tmp_path / "full")
    assert [p.name for p in (tmp_path / "full").iterdir()] == ["x"]


def test_a_backup_that_fails_does_not_stop_the_withdrawal_and_is_made_at_the_next_start(firm, tmp_path, monkeypatch):
    app = restart(firm, backups=tmp_path / "backups")
    with monkeypatch.context() as m:
        m.setattr(app, "backup", lambda folder: (_ for _ in ()).throw(OSError("disk full")))
        app.revoke("m_acme")
    assert app.last_backup is None and "m_acme" not in app.store.matters() and app.audit.records()[-1]["outcome"] == "backup_failed"
    app = restart(app, backups=tmp_path / "backups")
    assert app.last_backup.exists() and restart(app, backups=tmp_path / "backups").last_backup is None  # once


def test_a_withdrawal_that_was_cut_off_is_finished_in_its_own_run_folder(firm, tmp_path, monkeypatch):
    monkeypatch.setattr(firm.store, "erase", lambda *a: (_ for _ in ()).throw(Stop()))
    with pytest.raises(Stop):
        firm.revoke("m_acme")
    firm.close()
    with pytest.raises(UnfinishedElsewhere, match="run"):  # a new master key now would lock the first folder for good
        App(tmp_path / "another", firm.keys, HashEmbedder(), honest)
    app = restart(firm)
    assert app.ask("bob", "m_beta", "delivery")["hits"] and "m_acme" not in app.store.matters()
    app.close()
    App(tmp_path / "another", firm.keys, HashEmbedder(), honest)


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_stop_at_any_step_loses_no_other_matter_and_brings_nothing_back(cached, tmp_path, monkeypatch, when):
    cached.add_style("c_dr", "dr", "Start each entry with the date.", "partner.dr")
    cached.add_style("m_acme", "ma", "Name the buyer first, then the clause.", "partner.ma")
    cached.ask("alice", "m_acme", Q)
    cached.ask("bob", "m_beta", "delivery")
    cached.embedder.save()
    cached.close()
    names = "run", "keys", "cache"
    for n in names:
        shutil.move(tmp_path / n, tmp_path / "start" / n)
    (tmp_path / "start/cache/x").write_text("x")

    def begin(folder):
        return App(folder / "run", folder / "keys", DiskCache(Vectors(), folder / "cache"), honest, backups=folder / "backups")

    still_open, steps = 0, 0
    for at in range(1, 200):
        here = tmp_path / f"{when}{at}"
        shutil.copytree(tmp_path / "start", here)
        app, count = begin(here), [0]

        def cut(real, count=count, at=at):
            def step(*a, **k):
                count[0] += 1
                if count[0] == at and when == "before":
                    raise Stop()
                try:
                    return real(*a, **k)
                finally:
                    if count[0] == at:
                        raise Stop()

            return step

        with monkeypatch.context() as m:  # every way in which a file is changed
            for name in ("replace", "fsync", "unlink", "rename", "rmdir"):
                m.setattr(os, name, cut(getattr(os, name)))
            m.setattr(shutil, "copyfile", cut(shutil.copyfile))
            try:
                app.revoke("m_acme")
                done = True
            except Stop:
                done = False
        app.close()
        app = begin(here)
        assert app.ask("bob", "m_beta", "delivery")["hits"] and app._style_for("dr", "m_beta")[1] == ["c_dr"], at
        if "m_acme" not in app.gate.withdrawn:  # stopped before it was on the list: nothing has happened yet
            assert app.ask("alice", "m_acme", Q)["hits"] and still_open == steps, at
            still_open += 1
            app.revoke("m_acme")
        steps += 1
        with pytest.raises(PermissionError):
            app.ask("alice", "m_acme", Q)
        with pytest.raises(Withdrawn):
            app.add_matter("m_acme", "ma", cached.acme)
        assert leftovers(app, cached.acme, *(here / n for n in names)) == [] and len(masters(app.keys)) == 1, at
        assert "Nothing of this matter was found" in app.certificate("m_acme") and app.audit.verify(), at
        app.close()
        newest = max((p for p in (here / "backups").iterdir() if p.suffix != ".part"), key=lambda p: p.stat().st_mtime_ns)
        copy = App(newest, here / "keys", HashEmbedder(), honest)  # and there is a backup that opens
        assert copy.ask("bob", "m_beta", "delivery")["hits"], at
        copy.close()
        shutil.rmtree(here)
        if done:
            break
    assert done and 1 <= still_open <= 3 and steps > 25, (still_open, steps)

"""Tests for offline_proof.py."""

import re
import socket
from pathlib import Path

import pytest

import demo
import offline_proof
from legal_ai import llm
from legal_ai.app import App


# ---- the offline proof (F17) -----------------------------------------------------------------------------------------
def test_no_connection_leaves_this_computer(proof, capsys):
    code, said = proof()
    assert code == 0 and "**PASSED**" in said and "NOT PASSED" not in said, said
    for words in (
        "Date",
        "Commit",
        "no model",
        "hash",
        "Network adapters",
        "HK$",
        "港幣",
        "RISK NOTE",
        "DELETION CERTIFICATE",
        "sealed question",
        "log unbroken: True",
    ):
        assert words in said, words
    assert said.index("RISK NOTE") < said.index("DELETION CERTIFICATE") < said.index("sealed question")
    assert not list(proof.temp.iterdir())  # its folders are gone, with the keys
    for private in (Path.home().name, str(proof.temp), socket.gethostname()):
        assert not re.search(rf"\b{re.escape(private)}\b", said)  # the file may be shown to others
    assert not offline_proof.GUARD.on


def test_the_proof_starts_only_when_the_network_is_off(proof):
    answers, asked = [["1.1.1.1"], ["1.1.1.1"], [], []], []
    code, said = proof(lambda: answers.pop(0), lambda words: asked.append(words) or "")
    assert code == 0 and len(asked) == 2 and "Wi-Fi" in asked[0] and not answers  # asked again, and looked again at the end


def test_the_proof_fails_if_the_network_came_back(proof):
    answers = [[], ["1.1.1.1"]]
    code, said = proof(lambda: answers.pop(0))
    assert code == 1 and "**NOT PASSED**" in said and "1.1.1.1" in said.split("NOT PASSED")[1][:400]


def test_the_proof_fails_if_the_program_asks_for_another_address(proof, monkeypatch):
    real = App.revoke

    def revoke(self, *a, **k):
        try:
            socket.create_connection(("192.0.2.1", 9), timeout=1)
        except OSError:
            pass  # also if the program hides it
        return real(self, *a, **k)

    monkeypatch.setattr(App, "revoke", revoke)
    code, said = proof()
    assert code == 1 and "192.0.2.1" in said and "refused" in said


def test_the_guard_refuses_every_other_address():
    guard = offline_proof.GUARD
    with socket.create_server(("127.0.0.1", 0)) as here, guard:
        with socket.create_connection(here.getsockname()):
            pass
        for call in (
            lambda: socket.create_connection(("192.0.2.1", 9), timeout=1),
            lambda: socket.getaddrinfo("example.com", 80),
            lambda: socket.gethostbyname("example.com"),
            lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("192.0.2.1", 9)),
            lambda: socket.create_server(("0.0.0.0", 0)),
        ):
            with pytest.raises(OSError, match="refused by the offline proof"):
                call()
    assert {r.address for r in guard.rows if not r.allowed} == {"192.0.2.1", "example.com", "0.0.0.0"}
    assert any(r.allowed and r.address == "127.0.0.1" for r in guard.rows)
    socket.create_server(("0.0.0.0", 0)).close()  # only while the proof runs


def test_the_connections_of_ollama_are_judged_too(monkeypatch):
    psutil = pytest.importorskip("psutil")

    def A(ip, port):
        return type("addr", (), {"ip": ip, "port": port})()

    def conn(pid, here, there=(), status="ESTABLISHED"):
        return type("c", (), {"pid": pid, "laddr": here, "raddr": there, "status": status})()

    who = {1: "ollama.exe", 2: "llama-server.exe", 3: None}
    monkeypatch.setattr(offline_proof, "whose", who.get)
    monkeypatch.setattr(
        psutil,
        "net_connections",
        lambda kind: [
            conn(1, A("127.0.0.1", 11434), status="LISTEN"),
            conn(1, A("127.0.0.1", 11434), A("127.0.0.1", 5000)),
            conn(3, A("10.0.0.2", 5), A("8.8.8.8", 443)),
            conn(None, A("0.0.0.0", 5)),
        ],
    )
    with offline_proof.GUARD as guard:
        guard.look()
    assert {r.who for r in guard.rows} == {"ollama.exe"} and all(r.allowed for r in guard.rows)
    monkeypatch.setattr(
        psutil,
        "net_connections",
        lambda kind: [conn(1, A("10.0.0.2", 7), A("34.36.133.15", 443), "SYN_SENT"), conn(2, A("0.0.0.0", 8080), status="LISTEN")],
    )
    with guard:
        guard.look()
    assert {(r.who, r.address) for r in guard.rows if not r.allowed} == {("ollama.exe", "34.36.133.15"), ("llama-server.exe", "0.0.0.0")}


def test_the_model_server_must_run_on_this_computer(world, ollama, monkeypatch):
    for call in (lambda host: llm.post([], host=host), lambda host: llm.load(host=host)):
        for host in ("http://example.com", "http://192.168.1.5:11434", "http://127.0.0.1.example.com", "http://127.0.0.1@example.com"):
            with pytest.raises(ValueError, match="on this computer"):
                call(host)
    assert not llm.forget(host="http://example.com")["cleared"]
    with pytest.raises(SystemExit, match="REFUSED.*on this computer"):
        demo.build(demo.options(["--dataset", "x", "--host", "http://example.com"]))
    monkeypatch.setenv("http_proxy", "http://192.0.2.1:9")
    monkeypatch.setenv("no_proxy", "")
    ollama.reply = 200, {"done_reason": "load"}
    assert llm.load(host=ollama.url) < 5  # a proxy of the computer never gets a prompt


# ---- what the real model showed in the jobs --------------------------------------------------------------------------
def test_the_proof_runs_without_ipv6(proof, monkeypatch):
    before, real = socket.has_ipv6, App.revoke

    def revoke(self, *a, **k):
        if socket.has_ipv6:  # urllib3 tries it like this when it is loaded
            socket.create_server(("::1", 0), family=socket.AF_INET6).close()
        return real(self, *a, **k)

    monkeypatch.setattr(App, "revoke", revoke)
    code, said = proof()
    assert code == 0 and "::1" not in said and socket.has_ipv6 == before

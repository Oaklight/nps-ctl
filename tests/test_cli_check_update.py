"""Tests for `nps-ctl edge check-update` and `client check-update`."""

from __future__ import annotations

import argparse
import json
from types import SimpleNamespace

import pytest

import nps_ctl.cli.cmd_updates as cmd_updates
from nps_ctl.cli.parser import create_parser
from nps_ctl.updates import check_targets, classify, parse_version


class FakeCluster:
    """Cluster stub with two edges and two NPC clients."""

    edge_names = ["edge-a", "edge-b"]
    npc_client_names = ["npc-a", "npc-b"]

    def __init__(self, *_args):
        pass

    def get_edge(self, name):
        return SimpleNamespace(ssh_host=f"{name}.invalid")

    def get_npc_client(self, name):
        return SimpleNamespace(ssh_host=f"{name}.invalid", ssh_user="root")


def _args(**overrides):
    values = {
        "config": "ignored",
        "edge": None,
        "all": False,
        "client": None,
        "json": True,
        "latest": "v0.35.6",
        "strict": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def _patch(monkeypatch, versions):
    """Route version reads to a dict keyed by ssh_host; Exception values raise."""

    def reader(ssh_host, binary, ssh_user=""):
        value = versions[ssh_host]
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(cmd_updates, "NPSCluster", FakeCluster)
    real = cmd_updates.check_targets
    monkeypatch.setattr(
        cmd_updates,
        "check_targets",
        lambda targets, binary, latest: real(targets, binary, latest, reader=reader),
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("v0.34.7", (0, 34, 7)),
        ("Version: 0.35.6\nCore version: 0.34.0", (0, 35, 6)),
        ("NPS not installed", None),
    ],
)
def test_parse_version(text, expected):
    assert parse_version(text) == expected


@pytest.mark.parametrize(
    ("installed", "expected"),
    [
        ("0.34.7", "update"),
        ("0.35.6", "current"),
        ("0.36.0", "ahead"),
        ("0.9.0", "update"),
        (None, "unknown"),
        ("garbage", "unknown"),
    ],
)
def test_classify_compares_numerically(installed, expected):
    assert classify(installed, "v0.35.6") == expected


def test_check_targets_keeps_order_and_reports_errors():
    def reader(host, binary, user):
        if host == "bad":
            raise RuntimeError("boom")
        return "0.35.6"

    rows = check_targets(
        [("a", "good", ""), ("b", "bad", ""), ("c", "", "")],
        "nps",
        "v0.35.6",
        reader=reader,
    )
    assert [r.name for r in rows] == ["a", "b", "c"]
    assert [r.state for r in rows] == ["current", "error", "error"]
    assert rows[1].error == "boom"


def test_edge_check_update_json_reports_outdated(monkeypatch, capsys):
    _patch(monkeypatch, {"edge-a.invalid": "0.34.7", "edge-b.invalid": "0.35.6"})

    assert cmd_updates.cmd_edge_check_update(_args()) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["latest"] == "v0.35.6"
    assert [e["state"] for e in payload["edges"]] == ["update", "current"]
    assert payload["summary"] == {"total": 2, "outdated": 1, "failed": 0}


def test_strict_exits_nonzero_when_update_available(monkeypatch):
    _patch(monkeypatch, {"edge-a.invalid": "0.34.7", "edge-b.invalid": "0.35.6"})

    assert cmd_updates.cmd_edge_check_update(_args(strict=True)) == 1


def test_strict_passes_when_everything_is_current(monkeypatch):
    _patch(monkeypatch, {"edge-a.invalid": "0.35.6", "edge-b.invalid": "0.35.6"})

    assert cmd_updates.cmd_edge_check_update(_args(strict=True)) == 0


def test_unreachable_target_exits_nonzero(monkeypatch, capsys):
    _patch(
        monkeypatch,
        {"npc-a.invalid": "0.35.6", "npc-b.invalid": RuntimeError("ssh down")},
    )

    assert cmd_updates.cmd_client_check_update(_args()) == 1

    payload = json.loads(capsys.readouterr().out)
    assert payload["clients"][1]["error"] == "ssh down"
    assert payload["summary"]["failed"] == 1


def test_edge_filter_checks_only_that_edge(monkeypatch, capsys):
    _patch(monkeypatch, {"edge-b.invalid": "0.35.6"})

    assert cmd_updates.cmd_edge_check_update(_args(edge="edge-b")) == 0

    assert [e["name"] for e in json.loads(capsys.readouterr().out)["edges"]] == [
        "edge-b"
    ]


def test_edge_and_all_conflict_is_a_usage_error(monkeypatch):
    monkeypatch.setattr(cmd_updates, "NPSCluster", FakeCluster)

    assert cmd_updates.cmd_edge_check_update(_args(edge="edge-a", all=True)) == 2


def test_unknown_edge_fails(monkeypatch):
    monkeypatch.setattr(cmd_updates, "NPSCluster", FakeCluster)

    assert cmd_updates.cmd_edge_check_update(_args(edge="nope")) == 1


def test_github_failure_exits_nonzero(monkeypatch, capsys):
    monkeypatch.setattr(cmd_updates, "NPSCluster", FakeCluster)

    def fail():
        raise RuntimeError("offline")

    monkeypatch.setattr(cmd_updates, "fetch_latest_version", fail)

    assert cmd_updates.cmd_edge_check_update(_args(latest=None)) == 1
    assert json.loads(capsys.readouterr().out) == {"error": "offline"}


def test_parser_registers_both_commands():
    parser = create_parser()

    edge = parser.parse_args(["edge", "check-update", "--strict", "--latest", "v1.0.0"])
    client = parser.parse_args(["client", "check-update", "-c", "npc-a", "--json"])

    assert (edge.strict, edge.latest, edge.requires_config) == (True, "v1.0.0", True)
    assert (client.client, client.json) == ("npc-a", True)

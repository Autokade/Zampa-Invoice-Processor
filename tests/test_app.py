"""Tests for the whole app through its web address, with a stand-in for the AI and a temporary database."""
import json
import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app import db, reader, service
from app.main import app
from tests.test_reader import CASES, FIRST, Failure, ai, answer, pdf  # noqa: F401


@pytest.fixture
def web(ai, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(service, "PAUSE", 0)
    monkeypatch.setenv("DATABASE_URL", os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("APP_PASSWORD", "")
    with TestClient(app) as client:
        db.clear()
        client.ai = ai
        yield client
        wait_for_all()


def wait_for_all():
    end = time.time() + 10
    while service.live:
        assert time.time() < end, "a run did not finish"
        time.sleep(0.01)


def run(web, case, **changes):
    web.ai[FIRST] = answer(case, **changes)
    run_id = web.post("/api/runs", files={"file": (CASES[case]["file"], pdf(case))}).json()["id"]
    wait_for_all()
    return web.get(f"/api/runs/{run_id}").json()


def review(web, result, decision="approve", **body):
    return web.post(f"/api/runs/{result['id']}/review", json={"decision": decision, **body})


def order(web, po):
    return next(o for o in web.get("/api/orders").json() if o["po_number"] == po)


def test_all_invoices_and_the_history(web):
    results = [run(web, i) for i in range(len(CASES))]
    assert [r["decision"] for r in results] == [c["expected_decision"] for c in CASES]
    assert all(len(r["stages"]) == 9 and r["stages"][-1]["status"] == "pass" for r in results)
    assert [s["status"] for s in results[6]["stages"][5:7]] == ["skipped", "skipped"]
    assert [r["id"] for r in web.get("/api/runs").json()] == [r["id"] for r in reversed(results)]
    assert order(web, "PO-1043")["billed"] == "180000.00" and order(web, "PO-1043")["lines"][0]["billed"] == "90"


def test_removed_value_is_reported(web):
    result = run(web, 4, before_tax="156000.00")
    assert result["removed"] == ["before_tax"] and "not printed" in json.dumps(result["stages"][1])


def test_person_confirms_the_order(web):
    held = run(web, 4)
    assert review(web, held).status_code == 409                       # no order chosen yet
    first = review(web, held, po_number="PO-1051").json()
    assert first["done"] is False and "no quantity" in " ".join(first["problems"])
    assert order(web, "PO-1051")["billed"] == "0"                     # nothing changes before confirming
    assert review(web, held, po_number="PO-1051", confirm=True, note="ok").json()["done"]
    after = web.get(f"/api/runs/{held['id']}").json()
    assert (after["decision"], after["rules_decision"], after["review"]["note"]) == ("approve", "needs_review", "ok")
    assert order(web, "PO-1051")["billed"] == "156000.00"
    assert order(web, "PO-1051")["no_quantities"] == ["UNI-2026-311"]
    assert review(web, held, "reject").status_code == 409             # decided only once


def test_approving_checks_the_balance_again(web):
    held = run(web, 1, invoice_date=None)
    run(web, 2)
    run(web, 3)                                                       # 30 + 20 chairs are now approved
    problems = " ".join(review(web, held).json()["problems"])
    assert "10 too many" in problems


def test_rejected_by_a_person_frees_the_number(web):
    held = run(web, 0, invoice_date=None)
    assert review(web, held, "reject", confirm=True).json()["done"]
    assert run(web, 0)["decision"] == "approve"


def test_unknown_vendor_cannot_be_approved(web):
    held = run(web, 0, vendor_name="Someone Else", vendor_gstin=None)
    assert "vendor list" in review(web, held).json()["detail"]


def test_two_copies_at_once_are_not_both_approved(web):
    web.ai[FIRST] = answer(0)
    threads = [threading.Thread(target=service.start, args=(pdf(0), "x.pdf")) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    wait_for_all()
    assert sorted(r["decision"] for r in web.get("/api/runs").json()) == ["approve", "reject", "reject"]


def test_ai_failure_can_be_run_again(web):
    web.ai.update({m: Failure(429) for m in reader.MODELS})
    run_id = web.post("/api/samples/01_normal.pdf/run").json()["id"]
    wait_for_all()
    failed = web.get(f"/api/runs/{run_id}").json()
    assert failed["status"] == "failed" and "free AI limit" in failed["headline"]
    assert review(web, failed).status_code == 409
    web.ai[FIRST] = answer(0)
    again = web.post(f"/api/runs/{run_id}/retry").json()["id"]
    wait_for_all()
    assert web.get(f"/api/runs/{again}").json()["decision"] == "approve"
    assert web.post(f"/api/runs/{again}/retry").status_code == 409


def test_unexpected_error_does_not_hang(web, monkeypatch):
    monkeypatch.setattr(service, "decide", lambda *_: 1 / 0)
    assert run(web, 0)["status"] == "failed"


def test_wrong_file(web):
    run_id = web.post("/api/runs", files={"file": ("a.pdf", b"hello")}).json()["id"]
    wait_for_all()
    result = web.get(f"/api/runs/{run_id}").json()
    assert result["status"] == "failed" and "not a PDF" in result["headline"] and result["bad_file"]


def test_file_too_large(web):
    assert web.post("/api/runs", files={"file": ("a.pdf", b"0" * (reader.MAX_BYTES + 1))}).status_code == 413


def test_restart_closes_unfinished_runs(web):
    db.add("stuck", "a.pdf", {"stages": []}, b"")
    service.close_interrupted_runs()
    assert web.get("/api/runs/stuck").json()["status"] == "failed"


def test_pages_and_missing_things(web):
    assert "Invoice desk" in web.get("/").text
    assert web.get("/static/app.js").status_code == 200
    assert web.get("/api/runs/nope").status_code == web.get("/api/runs/nope/pdf").status_code == 404
    assert web.post("/api/samples/..%2Fvendors.csv/run").status_code == 404


def test_password(web, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "chairs-café")
    monkeypatch.setattr("time.sleep", lambda _: None)
    assert web.get("/api/runs").status_code == web.post("/api/reset").status_code == 401
    assert web.get("/static/app.js", follow_redirects=False).status_code == 303
    assert "Password" in web.get("/").text
    assert web.get("/health").status_code == 200
    web.cookies.set("invoice_desk", "made-up")
    assert web.get("/api/runs").status_code == 401
    web.cookies.clear()
    assert "wrong" in str(web.post("/login", data={"password": "no"}).url)
    assert "Check an invoice" in web.post("/login", data={"password": " chairs-café "}).text
    assert web.get("/api/runs").status_code == 200
    monkeypatch.setenv("APP_PASSWORD", "changed")
    assert web.get("/api/runs").status_code == 401


def test_online_needs_all_settings(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("DATABASE_URL", "")
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        with TestClient(app):
            pass

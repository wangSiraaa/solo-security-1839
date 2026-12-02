"""Synthetic records and reusable world builder for dispute tests/demo."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .dispute import (
    GRAPH_SCHEMA,
    RECEIPT_SCHEMA,
    ROSTER_SCHEMA,
    DisputeDesk,
    sign_signed_record,
)

DATE = "2026-11-20"
FIXED_NOW = "2026-11-20T12:00:00+00:00"

REQUESTER_ID = "EXT-HALL-X"
OTHER_REQUESTER_ID = "EXT-HALL-LEAK"
WITNESS_ID = "witness-W1"
GATE_A_SIGNER = "gate-A"
GATE_B_SIGNER = "gate-B"
FIELD_MAP_SIGNER = "field-map"
DUTY_OFFICE_SIGNER = "duty-office"

LOCKER_A = "L-JIA-A"
LOCKER_B = "L-YI-B"
PHYS_A = "PHYS-JIA-A1"
PHYS_B_OLD = "PHYS-YI-B1"
PHYS_B_RESTORED = "PHYS-YI-C3"

OLD_GRAPH_ID = "CAB-GRAPH-OLD-20261120"
RESTORED_GRAPH_ID = "CAB-GRAPH-RESTORED-20261120"
SAME_NAME_GRAPH_ID = "CAB-GRAPH-SAME-NAME"
ROSTER_ID = "ROSTER-20261120-BEATS"
CASE_ID = "CASE-OLD-0001"
MISSING_CASE_ID = "CASE-MISSING-0002"
PRIVACY_CASE_ID = "CASE-PRIVACY-0003"
EMPLOYEE_ID = "E-7741"


def beat_clock(beat: int) -> str:
    return f"{DATE}T{int(beat):02d}:00:00+00:00"


def old_mutex_graph() -> dict[str, Any]:
    return {
        "schema": GRAPH_SCHEMA,
        "graph_id": OLD_GRAPH_ID,
        "version": 1,
        "issued_at": FIXED_NOW,
        "description": "合成先前一版实地柜图：A-01 与 B-02 是互斥实柜",
        "nodes": [
            {
                "locker_id": LOCKER_A,
                "locker_number": "A-01",
                "physical_locker_id": PHYS_A,
                "hall_id": "HALL-JIA",
                "area_id": "AREA-SECURE-1",
            },
            {
                "locker_id": LOCKER_B,
                "locker_number": "B-02",
                "physical_locker_id": PHYS_B_OLD,
                "hall_id": "HALL-YI",
                "area_id": "AREA-SECURE-1",
            },
        ],
        "mutex_groups": [[PHYS_A, PHYS_B_OLD]],
        "workspace_evidence": ["WE-FIELD-SURVEY-OLD-01", "WE-WORK-AREA-SHARED-01"],
    }


def restored_nonmutex_graph() -> dict[str, Any]:
    """The restored table maps the old B catalog id to a third physical cabinet."""
    return {
        "schema": GRAPH_SCHEMA,
        "graph_id": RESTORED_GRAPH_ID,
        "version": 2,
        "issued_at": "2026-11-21T09:00:00+00:00",
        "description": "真实恢复柜表：原乙柜编号 L-YI-B 现对应不互斥的第三柜 C-03",
        "nodes": [
            {
                "locker_id": LOCKER_A,
                "locker_number": "A-01",
                "physical_locker_id": PHYS_A,
                "hall_id": "HALL-JIA",
                "area_id": "AREA-SECURE-1",
            },
            {
                "locker_id": LOCKER_B,
                "locker_number": "C-03",
                "physical_locker_id": PHYS_B_RESTORED,
                "hall_id": "HALL-YI",
                "area_id": "AREA-OTHER-2",
            },
        ],
        "mutex_groups": [[PHYS_A, "PHYS-YI-C2"]],
        "workspace_evidence": ["WE-FIELD-SURVEY-RESTORED-02"],
    }


def same_display_name_graph() -> dict[str, Any]:
    """Two catalog entries display the same number but are different physical boxes."""
    return {
        "schema": GRAPH_SCHEMA,
        "graph_id": SAME_NAME_GRAPH_ID,
        "version": 1,
        "issued_at": FIXED_NOW,
        "description": "同名柜号但实柜不同，且不构成互斥",
        "nodes": [
            {
                "locker_id": "L-ALPHA-1",
                "locker_number": "CAB-07",
                "physical_locker_id": "PHYS-ALPHA-7",
                "hall_id": "HALL-JIA",
                "area_id": "AREA-1",
            },
            {
                "locker_id": "L-BETA-1",
                "locker_number": "CAB-07",
                "physical_locker_id": "PHYS-BETA-7",
                "hall_id": "HALL-YI",
                "area_id": "AREA-2",
            },
        ],
        "mutex_groups": [],
        "workspace_evidence": ["WE-FIELD-SURVEY-SAMENAME-03"],
    }


def standard_roster() -> dict[str, Any]:
    return {
        "schema": ROSTER_SCHEMA,
        "roster_id": ROSTER_ID,
        "date": DATE,
        "issued_by": "duty-office",
        "source_roll_call": "active-duty-roll-call",
        "rows": [
            {
                "row_id": "DUTY-A-BEATS-1-4",
                "date": DATE,
                "shift": "beats-1-to-4",
                "employee_id": EMPLOYEE_ID,
                "employee_name": "合成同一员",
                "locker_id": LOCKER_A,
                "first_beat": 1,
                "last_beat": 4,
            },
            {
                "row_id": "DUTY-B-BEATS-3-5",
                "date": DATE,
                "shift": "beats-3-to-5",
                "employee_id": EMPLOYEE_ID,
                "employee_name": "合成同一员",
                "locker_id": LOCKER_B,
                "first_beat": 3,
                "last_beat": 5,
            },
        ],
    }


def gate_receipt(
    *,
    receipt_id: str,
    signer_id: str,
    hall_id: str,
    gate_id: str,
    locker_id: str,
    first_beat: int,
    last_beat: int,
    employee_id: str = EMPLOYEE_ID,
    duplicate_of: str | None = None,
) -> dict[str, Any]:
    return {
        "schema": RECEIPT_SCHEMA,
        "id": receipt_id,
        "receipt_id": receipt_id,
        "hall_id": hall_id,
        "gate_id": gate_id,
        "signer_id": signer_id,
        "employee_id": employee_id,
        "employee_name": "合成同一员",
        "locker_id": locker_id,
        "date": DATE,
        "first_beat": first_beat,
        "last_beat": last_beat,
        "start_at": beat_clock(first_beat),
        "end_at": beat_clock(last_beat),
        "actual_events": [
            {"type": "check_in", "at_beat": first_beat, "at": beat_clock(first_beat)},
            {"type": "check_out", "at_beat": last_beat, "at": beat_clock(last_beat)},
        ],
        "retained_by_gate": gate_id,
        "source": "gatehouse self-retained incoming/outgoing return slip",
        "duplicate_of": duplicate_of,
    }


def build_standard_world(
    root: str | Path,
    *,
    case_id: str = CASE_ID,
    requester_id: str = REQUESTER_ID,
    recipient_id: str = "HALL-YI-B",
    graph: dict[str, Any] | None = None,
    include_receipts: tuple[str, ...] = ("A", "B"),
    grant_sides: tuple[str, ...] = ("A", "B"),
    witness_state: str = "present",
    deadline_beat: int | None = 8,
    submitted_beat: int = 5,
) -> dict[str, Any]:
    """Create a reopened-capable desk with the prompt's normal synthetic records."""
    base = Path(root)
    desk_root = base / "appeal-desk"
    desk = DisputeDesk(desk_root, clock=lambda: FIXED_NOW)

    desk.register_requester(requester_id, "合成外馆申诉台", note="synthetic requesting hall")
    for signer_id, role, name in (
        (WITNESS_ID, "witness", "共认可馆内见证岗 W1"),
        (GATE_A_SIGNER, "gate", "甲馆门房 A"),
        (GATE_B_SIGNER, "gate", "乙馆门房 B"),
        (FIELD_MAP_SIGNER, "field_map", "实地柜图测绘签认"),
        (DUTY_OFFICE_SIGNER, "duty_office", "值班册签发席"),
        ("appeal-desk", "appeal_desk", "申诉台"),
    ):
        desk.register_signer(signer_id, role, display_name=name)

    graph_doc = graph or old_mutex_graph()
    sign_signed_record(graph_doc, desk.sealers[FIELD_MAP_SIGNER])
    desk.ingest_graph(graph_doc)

    external_dir = base / "external-hall"
    external_dir.mkdir(parents=True, exist_ok=True)
    graph_copy = external_dir / "cabinet-graph.json"
    graph_copy.write_text(json.dumps(graph_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    roster = standard_roster()
    sign_signed_record(roster, desk.sealers[DUTY_OFFICE_SIGNER])
    desk.ingest_roster(roster)

    receipts: list[dict[str, Any]] = []
    if "A" in include_receipts:
        receipt_a = gate_receipt(
            receipt_id="GR-JIA-A-001",
            signer_id=GATE_A_SIGNER,
            hall_id="HALL-JIA",
            gate_id="GATE-JIA-A1",
            locker_id=LOCKER_A,
            first_beat=1,
            last_beat=4,
        )
        sign_signed_record(receipt_a, desk.sealers[GATE_A_SIGNER])
        receipts.append(desk.ingest_receipt(receipt_a))

        # A duplicate overlapping return is retained by the same gate and must
        # be merged into the one physical-locker on-duty interval.
        receipt_a_dup = gate_receipt(
            receipt_id="GR-JIA-A-001-DUP",
            signer_id=GATE_A_SIGNER,
            hall_id="HALL-JIA",
            gate_id="GATE-JIA-A1",
            locker_id=LOCKER_A,
            first_beat=2,
            last_beat=4,
            duplicate_of="GR-JIA-A-001",
        )
        sign_signed_record(receipt_a_dup, desk.sealers[GATE_A_SIGNER])
        receipts.append(desk.ingest_receipt(receipt_a_dup))

    if "B" in include_receipts:
        receipt_b = gate_receipt(
            receipt_id="GR-YI-B-001",
            signer_id=GATE_B_SIGNER,
            hall_id="HALL-YI",
            gate_id="GATE-YI-B1",
            locker_id=LOCKER_B,
            first_beat=3,
            last_beat=5,
        )
        sign_signed_record(receipt_b, desk.sealers[GATE_B_SIGNER])
        receipts.append(desk.ingest_receipt(receipt_b))

    grant_a_id: str | None = None
    grant_b_id: str | None = None
    if "A" in grant_sides:
        grant_a = desk.add_access_grant(
            requester_id=requester_id,
            locker_id=LOCKER_A,
            physical_locker_id=PHYS_A,
            date=DATE,
            first_beat=3,
            last_beat=3,
            grant_id="GRANT-VIEW-A-B3",
            reason="申诉方仅可看第三拍（第三拍到下一拍边界）的甲柜",
        )
        grant_a_id = grant_a["grant_id"]
    if "B" in grant_sides:
        grant_b = desk.add_access_grant(
            requester_id=requester_id,
            locker_id=LOCKER_B,
            physical_locker_id=PHYS_B_OLD,
            date=DATE,
            first_beat=3,
            last_beat=3,
            grant_id="GRANT-VIEW-B-B3",
            reason="申诉方仅可看第三拍（第三拍到下一拍边界）的乙柜",
        )
        grant_b_id = grant_b["grant_id"]

    if witness_state == "present":
        desk.set_witness_availability(WITNESS_ID, DATE, 1, 5, True)
    elif witness_state == "absent":
        desk.set_witness_availability(WITNESS_ID, DATE, 3, 3, False)
    # "none" leaves no availability window, which the desk treats as absent.

    case = desk.submit_appeal(
        case_id=case_id,
        requester_id=requester_id,
        recipient_id=recipient_id,
        date=DATE,
        locker_ids=[LOCKER_A, LOCKER_B],
        deadline_beat=deadline_beat,
        submitted_beat=submitted_beat,
        preferred_method="witness",
        witness_id=WITNESS_ID,
        title="合成旧班同一员串两互斥柜争议",
    )

    bundle = {
        "date": DATE,
        "fixed_now": FIXED_NOW,
        "graph": graph_doc,
        "roster": roster,
        "receipts": receipts,
        "case": case,
        "grant_a_id": grant_a_id,
        "grant_b_id": grant_b_id,
    }
    (base / "synthetic-records.json").write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return {
        "desk": desk,
        "base": base,
        "desk_root": desk_root,
        "external_graph_path": graph_copy,
        "graph": graph_doc,
        "roster": roster,
        "receipts": receipts,
        "case_id": case_id,
        "grant_a_id": grant_a_id,
        "grant_b_id": grant_b_id,
        "requester_id": requester_id,
    }

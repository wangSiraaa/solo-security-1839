"""Confidential locker double-posting dispute intake.

This module is deliberately independent of the recovery tape's artifact catalog:
the tape terminal supplies sealed duty/locker tables, while this desk models the
gatehouse return slips, beat-level visibility grants, physical locker graphs,
witness letters, and paired short coupons.

The core safety rule is that an internal assessment may retain the full overlap
for the duty desk, but every outward receipt/notice is projected through the
requester's current grants.  A blocked send never contains the disputed beats or
absolute employee identifiers.
"""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from .canonical import canonical_bytes, sha256_bytes
from .sealer import ReceiptError, TestSealer

DISPUTE_STATE_SCHEMA = "duty-tape.dispute-desk-state/v1"
CASE_SCHEMA = "duty-tape.dispute-case/v1"
GRAPH_SCHEMA = "duty-tape.locker-graph/v1"
ROSTER_SCHEMA = "duty-tape.beat-duty-roster/v1"
RECEIPT_SCHEMA = "duty-tape.gate-return-receipt/v1"
LETTER_SCHEMA = "duty-tape.witness-conflict-letter/v1"
COUPON_SCHEMA = "duty-tape.gate-short-coupon/v1"
PACKAGE_SCHEMA = "duty-tape.coupon-package/v1"
NOTICE_SCHEMA = "duty-tape.repost-notice/v1"
REJECTION_SCHEMA = "duty-tape.dispute-rejection-receipt/v1"

DEFAULT_DISPUTE_SIGNER_KEYS = {
    "appeal-desk": b"duty-tape-dispute-appeal-desk-test-key-v1",
    "witness-W1": b"duty-tape-dispute-witness-w1-test-key-v1",
    "gate-A": b"duty-tape-dispute-gate-a-test-key-v1",
    "gate-B": b"duty-tape-dispute-gate-b-test-key-v1",
    "field-map": b"duty-tape-dispute-field-map-test-key-v1",
    "duty-office": b"duty-tape-dispute-duty-office-test-key-v1",
}

SAFE_REJECTION_MESSAGES = {
    "materials_required": "值班册有安排，但缺少可核验的真实到岗回条；请补交资料后再受理。",
    "mutex_not_established": "按当前启用的实地柜图，不能确认所指两个实柜互斥；本案不发重岗通知。",
    "not_authorized": "当前请求方对该争议拍和相关柜位没有有效查看权；不得按旧授权寄出。",
    "deadline_passed": "已超过申诉台规定的最迟办结拍，本案不能再发出通知。",
    "witness_absent": "共认可见证岗当前不在场，该拍按规则候办。",
    "witness_letter_missing": "已核冲突尚缺共认可见证岗签署的最少字段新签函。",
    "coupon_package_missing": "两侧门房尚未交出配套且可逐张验签的授权区间短联。",
    "attestation_invalid": "签证文件未通过署名或范围校验，不能寄出。",
    "attestation_stale": "签证文件对应的冲突范围或柜图已变化，不能沿用旧签函寄出。",
}


class DisputeError(ValueError):
    """Base class for dispute desk validation and workflow errors."""


class AttestationNotReady(DisputeError):
    def __init__(self, reason_code: str, message: str | None = None, assessment: dict[str, Any] | None = None):
        super().__init__(message or SAFE_REJECTION_MESSAGES.get(reason_code, reason_code))
        self.reason_code = reason_code
        self.assessment = assessment


def utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(6)}"


def digest_obj(obj: Any) -> str:
    return sha256_bytes(canonical_bytes(obj))


def atomic_write_json(path: str | os.PathLike[str], obj: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, sort_keys=True, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)


def load_json(path: str | os.PathLike[str], default: Any) -> Any:
    p = Path(path)
    if not p.exists():
        return default
    with p.open("r", encoding="utf-8") as f:
        return json.load(f)


def inclusive_window(first_beat: int, last_beat: int) -> dict[str, int]:
    """Convert inclusive beat labels to a half-open ``[start, end)`` window."""
    first = int(first_beat)
    last = int(last_beat)
    if last < first:
        raise DisputeError("beat window ends before it starts")
    return {"start_beat": first, "end_beat": last + 1}


def window_from_doc(doc: Mapping[str, Any]) -> tuple[int, int] | None:
    """Return a normalized half-open beat window from common record shapes."""
    if not isinstance(doc, Mapping):
        return None
    window = doc.get("window")
    if isinstance(window, Mapping) and "start_beat" in window and "end_beat" in window:
        return int(window["start_beat"]), int(window["end_beat"])
    if "start_beat" in doc and "end_beat" in doc:
        return int(doc["start_beat"]), int(doc["end_beat"])
    if "first_beat" in doc and "last_beat" in doc:
        return int(doc["first_beat"]), int(doc["last_beat"]) + 1
    if "beat" in doc:
        beat = int(doc["beat"])
        return beat, beat + 1
    return None


def merge_ranges(ranges: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge overlapping or touching half-open integer ranges."""
    valid = sorted((int(s), int(e)) for s, e in ranges if int(e) > int(s))
    merged: list[list[int]] = []
    for start, end in valid:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    return [(s, e) for s, e in merged]


def intersect_ranges(a: tuple[int, int], b: tuple[int, int]) -> tuple[int, int] | None:
    start = max(a[0], b[0])
    end = min(a[1], b[1])
    return (start, end) if end > start else None


def intersect_with_union(base: tuple[int, int], union_ranges: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for part in merge_ranges(union_ranges):
        hit = intersect_ranges(base, part)
        if hit is not None:
            out.append(hit)
    return merge_ranges(out)


def intersect_range_lists(left: Iterable[tuple[int, int]], right: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for a in left:
        for b in right:
            hit = intersect_ranges(a, b)
            if hit is not None:
                out.append(hit)
    return merge_ranges(out)


def signed_payload_digest(doc: Mapping[str, Any]) -> str:
    unsigned = {k: v for k, v in doc.items() if k != "signature"}
    return digest_obj(unsigned)


def sign_signed_record(doc: dict[str, Any], sealer: TestSealer) -> dict[str, Any]:
    """Sign a canonical digest of the whole record with the test trusted sealer."""
    doc["signature"] = sealer.seal(
        {
            "schema": doc.get("schema"),
            "record_id": doc.get("id") or doc.get("graph_id") or doc.get("roster_id") or doc.get("receipt_id"),
            "document_digest": signed_payload_digest(doc),
            "signer_id": sealer.sealer_id,
            "signed_at_beat": doc.get("signed_at_beat"),
        }
    )
    return doc


def verify_signed_record(doc: Mapping[str, Any], sealers: Mapping[str, TestSealer]) -> dict[str, Any]:
    if not isinstance(doc, Mapping) or not isinstance(doc.get("signature"), dict):
        raise DisputeError("record has no detached signature")
    signature = doc["signature"]
    signer_id = signature.get("sealer_id")
    sealer = sealers.get(str(signer_id)) if signer_id is not None else None
    if sealer is None:
        raise DisputeError(f"no trusted signing key for signer {signer_id!r}")
    try:
        payload = sealer.verify(dict(signature))
    except ReceiptError as e:
        raise DisputeError(f"signature verification failed for {signer_id!r}: {e}") from e
    expected = signed_payload_digest(doc)
    if payload.get("document_digest") != expected:
        raise DisputeError("signed record content digest mismatch")
    if payload.get("schema") != doc.get("schema"):
        raise DisputeError("signature is for a different record schema")
    return payload


def are_physical_lockers_mutex(graph: Mapping[str, Any], physical_a: str, physical_b: str) -> bool:
    if physical_a == physical_b:
        return False
    for group in graph.get("mutex_groups", []):
        members = {str(x) for x in group}
        if physical_a in members and physical_b in members:
            return True
    return False


def graph_node(graph: Mapping[str, Any], locker_id: str) -> dict[str, Any] | None:
    for node in graph.get("nodes", []):
        if node.get("locker_id") == locker_id:
            return dict(node)
    return None


class DisputeDesk:
    """Durable appeal desk with append-only audit ledger."""

    def __init__(
        self,
        root: str | os.PathLike[str],
        *,
        sealers: Mapping[str, TestSealer] | None = None,
        clock: Callable[[], str] = utc_now,
    ) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_path = self.root / "dispute-state.json"
        self.ledger_path = self.root / "dispute-ledger.jsonl"
        self.outbox_root = self.root / "outbox"
        self.inbox_root = self.root / "inbox"
        self.outbox_root.mkdir(parents=True, exist_ok=True)
        self.inbox_root.mkdir(parents=True, exist_ok=True)
        self.clock = clock

        self.sealers: dict[str, TestSealer] = {
            signer_id: TestSealer(key, sealer_id=signer_id)
            for signer_id, key in DEFAULT_DISPUTE_SIGNER_KEYS.items()
        }
        if sealers:
            for key, sealer in sealers.items():
                self.sealers[sealer.sealer_id] = sealer
                # Also accept a caller's arbitrary mapping key when it is not the
                # sealer's own id.
                if key != sealer.sealer_id:
                    self.sealers[key] = sealer

        self.state = load_json(self.state_path, None)
        if self.state is None:
            self.state = self._default_state()
            self._save()
        if self.state.get("schema") != DISPUTE_STATE_SCHEMA:
            raise DisputeError("dispute state schema mismatch")
        if not self.ledger_path.exists():
            self.ledger_path.touch()

    def _default_state(self) -> dict[str, Any]:
        return {
            "schema": DISPUTE_STATE_SCHEMA,
            "created_at": self.clock(),
            "requesters": {},
            "grants": {},
            "signers": {},
            "witness_windows": [],
            "graphs": {},
            "active_graph_id": None,
            "rosters": {},
            "active_roster_id": None,
            "receipts": {},
            "cases": {},
            "letters": {},
            "packages": {},
            "notices": {},
            "rejection_receipts": [],
            "dispatches": [],
        }

    def _save(self) -> None:
        atomic_write_json(self.state_path, self.state)

    def _event(self, event_type: str, **fields: Any) -> dict[str, Any]:
        lines = [line for line in self.ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        seq = len(lines) + 1
        prev_hash = "sha256:GENESIS"
        if lines:
            prev_hash = json.loads(lines[-1]).get("event_hash", prev_hash)
        event: dict[str, Any] = {
            "seq": seq,
            "time": self.clock(),
            "event": event_type,
            "prev_hash": prev_hash,
        }
        event.update(fields)
        event["event_hash"] = sha256_bytes(canonical_bytes(event))
        with self.ledger_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return event

    def verify_ledger(self) -> dict[str, Any]:
        prev_hash = "sha256:GENESIS"
        count = 0
        with self.ledger_path.open("r", encoding="utf-8") as f:
            for lineno, line in enumerate(f, 1):
                if not line.strip():
                    continue
                event = json.loads(line)
                if event.get("prev_hash") != prev_hash:
                    raise DisputeError(f"dispute ledger prev_hash mismatch at line {lineno}")
                claimed = event.pop("event_hash", None)
                actual = sha256_bytes(canonical_bytes(event))
                event["event_hash"] = claimed
                if claimed != actual:
                    raise DisputeError(f"dispute ledger hash mismatch at line {lineno}")
                prev_hash = claimed
                count += 1
        return {"events": count, "tip": prev_hash, "valid": True}

    def history(self, event_types: Iterable[str] | None = None) -> list[dict[str, Any]]:
        wanted = set(event_types) if event_types is not None else None
        out: list[dict[str, Any]] = []
        if not self.ledger_path.exists():
            return out
        for line in self.ledger_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if wanted is None or event.get("event") in wanted:
                out.append(event)
        return out

    # ------------------------------------------------------------ configuration

    def register_requester(self, requester_id: str, name: str, *, note: str | None = None) -> dict[str, Any]:
        requester = {
            "requester_id": requester_id,
            "name": name,
            "note": note,
            "registered_at": self.clock(),
            "active": True,
        }
        self.state["requesters"][requester_id] = requester
        self._save()
        self._event("requester_registered", requester_id=requester_id, name=name)
        return requester

    def register_signer(
        self,
        signer_id: str,
        role: str,
        *,
        enabled: bool = True,
        display_name: str | None = None,
    ) -> dict[str, Any]:
        if role not in ("witness", "gate", "field_map", "duty_office", "appeal_desk"):
            raise DisputeError(f"unknown signer role {role!r}")
        signer = {
            "signer_id": signer_id,
            "role": role,
            "display_name": display_name or signer_id,
            "enabled": enabled,
            "registered_at": self.clock(),
        }
        self.state["signers"][signer_id] = signer
        self._save()
        self._event("third_party_signer_registered", signer_id=signer_id, role=role, enabled=enabled)
        return signer

    def add_access_grant(
        self,
        *,
        requester_id: str,
        locker_id: str,
        date: str,
        first_beat: int,
        last_beat: int | None = None,
        grant_id: str | None = None,
        physical_locker_id: str | None = None,
        reason: str = "appeal desk visibility grant",
    ) -> dict[str, Any]:
        if requester_id not in self.state["requesters"]:
            raise DisputeError(f"unknown requester {requester_id!r}")
        window = inclusive_window(first_beat, first_beat if last_beat is None else last_beat)
        grant = {
            "grant_id": grant_id or new_id("GRANT"),
            "requester_id": requester_id,
            "locker_id": locker_id,
            "physical_locker_id": physical_locker_id,
            "date": date,
            **window,
            "active": True,
            "revoked": False,
            "reason": reason,
            "created_at": self.clock(),
        }
        self.state["grants"][grant["grant_id"]] = grant
        self._save()
        self._event(
            "access_granted",
            grant_id=grant["grant_id"],
            requester_id=requester_id,
            locker_id=locker_id,
            date=date,
            start_beat=window["start_beat"],
            end_beat=window["end_beat"],
        )
        return grant

    def revoke_access_grant(self, grant_id: str, *, reason: str = "revoked by appeal desk") -> dict[str, Any]:
        grant = self.state["grants"].get(grant_id)
        if grant is None:
            raise DisputeError(f"unknown grant {grant_id!r}")
        grant["active"] = False
        grant["revoked"] = True
        grant["revoked_at"] = self.clock()
        grant["revocation_reason"] = reason
        self._save()
        self._event("access_revoked", grant_id=grant_id, reason=reason)
        return grant

    def revoke_locker_access(self, requester_id: str, locker_id: str, date: str | None = None) -> list[dict[str, Any]]:
        revoked: list[dict[str, Any]] = []
        for grant in self.state["grants"].values():
            if (
                grant.get("requester_id") == requester_id
                and grant.get("locker_id") == locker_id
                and (date is None or grant.get("date") == date)
                and grant.get("active")
            ):
                revoked.append(self.revoke_access_grant(grant["grant_id"], reason=f"single-locker access withdrawn: {locker_id}"))
        return revoked

    def set_witness_availability(
        self,
        signer_id: str,
        date: str,
        first_beat: int,
        last_beat: int,
        present: bool,
        *,
        replace_for_date: bool = True,
    ) -> dict[str, Any]:
        window = inclusive_window(first_beat, last_beat)
        if replace_for_date:
            self.state["witness_windows"] = [
                w for w in self.state["witness_windows"]
                if not (w.get("signer_id") == signer_id and w.get("date") == date)
            ]
        entry = {
            "signer_id": signer_id,
            "date": date,
            **window,
            "present": present,
            "recorded_at": self.clock(),
        }
        self.state["witness_windows"].append(entry)
        self._save()
        self._event("witness_availability_recorded", **{k: v for k, v in entry.items() if k != "recorded_at"})
        return entry

    def witness_available_at(self, signer_id: str, date: str, beat: int) -> bool:
        covering = [
            w
            for w in self.state["witness_windows"]
            if w.get("signer_id") == signer_id
            and w.get("date") == date
            and int(w["start_beat"]) <= int(beat) < int(w["end_beat"])
        ]
        if any(not w.get("present", False) for w in covering):
            return False
        return any(w.get("present", False) for w in covering)

    # ------------------------------------------------------------- evidence

    def ingest_graph(self, graph: dict[str, Any], *, verify: bool = True, activate: bool = True) -> dict[str, Any]:
        if graph.get("schema") != GRAPH_SCHEMA:
            raise DisputeError("bad locker graph schema")
        graph_id = graph.get("graph_id")
        if not isinstance(graph_id, str) or not graph_id:
            raise DisputeError("locker graph lacks graph_id")
        if verify:
            verify_signed_record(graph, self.sealers)
        self.state["graphs"][graph_id] = graph
        if activate or self.state.get("active_graph_id") is None:
            self.state["active_graph_id"] = graph_id
        self._save()
        self._event("locker_graph_ingested", graph_id=graph_id, version=graph.get("version"), activated=activate)
        return graph

    def activate_graph(self, graph_id: str) -> dict[str, Any]:
        if graph_id not in self.state["graphs"]:
            raise DisputeError(f"unknown locker graph {graph_id!r}")
        self.state["active_graph_id"] = graph_id
        self._save()
        self._event("locker_graph_activated", graph_id=graph_id)
        return self.state["graphs"][graph_id]

    def get_graph(self, graph_id: str | None = None) -> dict[str, Any]:
        gid = graph_id or self.state.get("active_graph_id")
        if gid is None or gid not in self.state["graphs"]:
            raise DisputeError("no active locker graph")
        return self.state["graphs"][gid]

    def ingest_roster(self, roster: dict[str, Any], *, verify: bool = True, activate: bool = True) -> dict[str, Any]:
        if roster.get("schema") != ROSTER_SCHEMA:
            raise DisputeError("bad beat duty roster schema")
        roster_id = roster.get("roster_id")
        if not isinstance(roster_id, str) or not roster_id:
            raise DisputeError("roster lacks roster_id")
        if verify:
            verify_signed_record(roster, self.sealers)
        if not isinstance(roster.get("rows"), list):
            raise DisputeError("roster has no rows")
        self.state["rosters"][roster_id] = roster
        if activate or self.state.get("active_roster_id") is None:
            self.state["active_roster_id"] = roster_id
        self._save()
        self._event("duty_roster_ingested", roster_id=roster_id, date=roster.get("date"), rows=len(roster["rows"]))
        return roster

    def activate_roster(self, roster_id: str) -> dict[str, Any]:
        if roster_id not in self.state["rosters"]:
            raise DisputeError(f"unknown roster {roster_id!r}")
        self.state["active_roster_id"] = roster_id
        self._save()
        self._event("duty_roster_activated", roster_id=roster_id)
        return self.state["rosters"][roster_id]

    def ingest_receipt(self, receipt: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
        if receipt.get("schema") != RECEIPT_SCHEMA:
            raise DisputeError("bad gate return receipt schema")
        receipt_id = receipt.get("receipt_id")
        if not isinstance(receipt_id, str) or not receipt_id:
            raise DisputeError("receipt lacks receipt_id")
        for field in ("employee_id", "locker_id", "date"):
            if not receipt.get(field):
                raise DisputeError(f"gate receipt {receipt_id} lacks {field}")
        if window_from_doc(receipt) is None:
            raise DisputeError(f"gate receipt {receipt_id} lacks beat interval")
        if verify:
            verify_signed_record(receipt, self.sealers)
        self.state["receipts"][receipt_id] = receipt
        self._save()
        self._event(
            "gate_receipt_verified",
            receipt_id=receipt_id,
            hall_id=receipt.get("hall_id"),
            locker_id=receipt.get("locker_id"),
            employee_id=receipt.get("employee_id"),
        )
        return receipt

    # ----------------------------------------------------------------- cases

    def submit_appeal(
        self,
        *,
        requester_id: str,
        date: str,
        locker_ids: Sequence[str] | list[str],
        deadline_beat: int | None = None,
        submitted_beat: int = 5,
        case_id: str | None = None,
        recipient_id: str | None = None,
        preferred_method: str = "witness",
        witness_id: str | None = None,
        title: str | None = None,
    ) -> dict[str, Any]:
        if requester_id not in self.state["requesters"]:
            raise DisputeError(f"unknown requester {requester_id!r}")
        if preferred_method not in ("witness", "coupons"):
            raise DisputeError("preferred method must be 'witness' or 'coupons'")
        cid = case_id or new_id("CASE")
        if cid in self.state["cases"]:
            raise DisputeError(f"case {cid} already exists; use reopen_case")
        case = {
            "schema": CASE_SCHEMA,
            "case_id": cid,
            "title": title or f"confidential locker dispute {cid}",
            "requester_id": requester_id,
            "recipient_id": recipient_id or requester_id,
            "date": date,
            "locker_ids": list(locker_ids),
            "deadline_beat": deadline_beat,
            "submitted_beat": submitted_beat,
            "preferred_method": preferred_method,
            "witness_id": witness_id,
            "status": "received",
            "created_at": self.clock(),
            "graph_id": None,
            "roster_id": None,
            "alias_map": {},
            "evaluations": [],
            "assessment": None,
            "attestation": {},
            "notice_ids": [],
            "history": [
                {
                    "at_beat": submitted_beat,
                    "time": self.clock(),
                    "event": "appeal_received",
                    "actor": requester_id,
                }
            ],
            "reopen_history": [],
        }
        self.state["cases"][cid] = case
        self._save()
        self._event(
            "appeal_submitted",
            case_id=cid,
            requester_id=requester_id,
            date=date,
            locker_ids=list(locker_ids),
            deadline_beat=deadline_beat,
        )
        return case

    def get_case(self, case_id: str) -> dict[str, Any]:
        case = self.state["cases"].get(case_id)
        if case is None:
            raise DisputeError(f"unknown case {case_id!r}")
        return case

    def reopen_case(
        self,
        case_id: str,
        *,
        reason: str,
        graph_id: str | None = None,
        roster_id: str | None = None,
        as_of_beat: int | None = None,
        actor: str = "appeal-desk",
    ) -> dict[str, Any]:
        case = self.get_case(case_id)
        if graph_id is not None:
            self.get_graph(graph_id)
            case["graph_id"] = graph_id
        if roster_id is not None:
            if roster_id not in self.state["rosters"]:
                raise DisputeError(f"unknown roster {roster_id!r}")
            case["roster_id"] = roster_id
        entry = {
            "time": self.clock(),
            "at_beat": as_of_beat,
            "actor": actor,
            "reason": reason,
            "graph_id": graph_id or case.get("graph_id"),
            "roster_id": roster_id or case.get("roster_id"),
        }
        case["reopen_history"].append(entry)
        case["history"].append({"event": "case_reopened", **entry})
        case["status"] = "reopened"
        self._save()
        self._event("case_reopened", case_id=case_id, reason=reason, graph_id=graph_id, as_of_beat=as_of_beat)
        return case

    def _case_alias(self, case: dict[str, Any], employee_id: str) -> str:
        aliases = case.setdefault("alias_map", {})
        if employee_id not in aliases:
            aliases[employee_id] = "ALIAS-" + digest_obj({"case_id": case["case_id"], "employee_id": employee_id}).split(":", 1)[1][:10].upper()
        return aliases[employee_id]

    def _active_roster(self, case: dict[str, Any]) -> dict[str, Any]:
        rid = case.get("roster_id") or self.state.get("active_roster_id")
        roster = self.state["rosters"].get(rid) if rid else None
        if roster is None:
            raise DisputeError("no verified duty roster is available")
        return roster

    def _active_graph(self, case: dict[str, Any]) -> dict[str, Any]:
        return self.get_graph(case.get("graph_id") or self.state.get("active_graph_id"))

    def _authorized_windows(
        self,
        case: dict[str, Any],
        locker_id: str,
        physical_locker_id: str,
        date: str,
        overlap: tuple[int, int],
    ) -> list[tuple[int, int]]:
        grants = [
            g
            for g in self.state["grants"].values()
            if g.get("requester_id") == case["requester_id"]
            and g.get("date") == date
            and g.get("active")
            and not g.get("revoked")
            and (g.get("locker_id") == locker_id or g.get("physical_locker_id") == physical_locker_id)
        ]
        windows = [(int(g["start_beat"]), int(g["end_beat"])) for g in grants]
        return intersect_with_union(overlap, windows)

    def _assessment_signing(self, case: dict[str, Any], assessment_method: str, conflicts: list[dict[str, Any]]) -> dict[str, Any]:
        if assessment_method == "witness":
            witness_id = case.get("witness_id")
            if not witness_id:
                witnesses = [s for s in self.state["signers"].values() if s.get("role") == "witness" and s.get("enabled")]
                witness_id = witnesses[0]["signer_id"] if witnesses else None
            ready = False
            if witness_id and conflicts and conflicts[0].get("authorized_windows"):
                first = conflicts[0]["authorized_windows"][0][0]
                date = conflicts[0]["date"]
                ready = bool(self.state["signers"].get(witness_id, {}).get("enabled")) and self.witness_available_at(witness_id, date, first)
            return {"method": "witness", "signer_id": witness_id, "ready": ready, "required_artifact": LETTER_SCHEMA}
        # Coupon issuance is a separate gatehouse signing action.  Core evidence
        # is ready when both source receipts and their gate keys are present.
        ready = bool(conflicts)
        missing_signers: list[str] = []
        if conflicts:
            for side in conflicts[0]["lockers"]:
                signer_id = side.get("gate_signer_id")
                if signer_id not in self.sealers or not self.state["signers"].get(signer_id, {}).get("enabled", True):
                    missing_signers.append(signer_id or side.get("gate_id", "?"))
        return {
            "method": "coupons",
            "ready": ready and not missing_signers,
            "missing_signers": missing_signers,
            "required_artifact": PACKAGE_SCHEMA,
            "package_id": case.get("attestation", {}).get("coupon_package_id"),
        }

    def evidence_for_case(self, case_id: str, conflict_id: str | None = None) -> dict[str, Any]:
        """Return the duty desk's inspectable supporting receipts for a conflict."""
        case = self.get_case(case_id)
        assessment = case.get("assessment")
        if assessment is None:
            assessment = self.evaluate_case(case_id, persist=False)
        conflicts = assessment.get("conflicts", [])
        if conflict_id is not None:
            conflict = next((c for c in conflicts if c.get("conflict_id") == conflict_id), None)
            if conflict is None:
                raise DisputeError(f"unknown conflict {conflict_id!r}")
        else:
            conflict = conflicts[0] if conflicts else None

        receipt_ids: list[str] = []
        if conflict is not None:
            for side in conflict.get("lockers", []):
                for rid in side.get("receipt_ids", []):
                    if rid not in receipt_ids:
                        receipt_ids.append(rid)
        receipts = [self.state["receipts"][rid] for rid in receipt_ids if rid in self.state["receipts"]]
        return {
            "case_id": case_id,
            "conflict_id": conflict.get("conflict_id") if conflict else None,
            "assessment_status": assessment.get("status"),
            "conflict": conflict,
            "supporting_receipt_ids": receipt_ids,
            "supporting_receipts": receipts,
            "roster_id": assessment.get("roster_id") or case.get("roster_id"),
            "graph_id": assessment.get("graph_id") or case.get("graph_id") or self.state.get("active_graph_id"),
        }

    def evaluate_case(
        self,
        case_id: str,
        *,
        method: str = "witness",
        as_of_beat: int | None = None,
        persist: bool = True,
    ) -> dict[str, Any]:
        case = self.get_case(case_id)
        if method not in ("witness", "coupons"):
            raise DisputeError("method must be witness or coupons")
        graph = self._active_graph(case)
        roster = self._active_roster(case)
        date = case["date"]
        wanted_lockers = set(case["locker_ids"])

        receipts = [
            dict(r)
            for r in self.state["receipts"].values()
            if r.get("date") == date and r.get("locker_id") in wanted_lockers
        ]
        for receipt in receipts:
            verify_signed_record(receipt, self.sealers)

        roster_rows = [
            row
            for row in roster.get("rows", [])
            if row.get("date") == date and row.get("locker_id") in wanted_lockers
        ]

        # Verify the roster/receipt pair before any conflict reasoning.
        missing_materials: list[dict[str, Any]] = []
        valid_receipts: list[dict[str, Any]] = []
        for receipt in receipts:
            rw = window_from_doc(receipt)
            matched = []
            for row in roster_rows:
                rw_row = window_from_doc(row)
                if (
                    row.get("employee_id") == receipt.get("employee_id")
                    and row.get("locker_id") == receipt.get("locker_id")
                    and rw is not None
                    and rw_row is not None
                    and intersect_ranges(rw, rw_row) is not None
                ):
                    matched.append(row.get("row_id"))
            if not matched:
                missing_materials.append(
                    {
                        "kind": "roster_receipt_mismatch",
                        "receipt_id": receipt.get("receipt_id"),
                        "locker_id": receipt.get("locker_id"),
                        "reason": "receipt does not overlap a verified roster assignment",
                    }
                )
            else:
                receipt["_matched_roster_rows"] = matched
                valid_receipts.append(receipt)

        covered_roster_keys: set[tuple[str, str]] = set()
        for receipt in valid_receipts:
            covered_roster_keys.add((str(receipt.get("employee_id")), str(receipt.get("locker_id"))))
        for row in roster_rows:
            key = (str(row.get("employee_id")), str(row.get("locker_id")))
            row_window = window_from_doc(row)
            has_receipt = any(
                r.get("employee_id") == row.get("employee_id")
                and r.get("locker_id") == row.get("locker_id")
                and window_from_doc(r) is not None
                and row_window is not None
                and intersect_ranges(window_from_doc(r), row_window) is not None
                for r in valid_receipts
            )
            if not has_receipt:
                missing_materials.append(
                    {
                        "kind": "scheduled_without_real_arrival",
                        "row_id": row.get("row_id"),
                        "employee_id": row.get("employee_id"),
                        "locker_id": row.get("locker_id"),
                        "roster_window": list(row_window) if row_window else None,
                    }
                )

        # Group merged intervals by the SAME employee and the SAME physical
        # locker.  Logical locker ids from different graph generations are not
        # collapsed merely because their text/number looks similar.
        groups: dict[tuple[str, str], dict[str, Any]] = {}
        unresolved: list[dict[str, Any]] = []
        for receipt in valid_receipts:
            node = graph_node(graph, str(receipt["locker_id"]))
            if node is None:
                unresolved.append({"receipt_id": receipt["receipt_id"], "locker_id": receipt["locker_id"]})
                continue
            key = (str(receipt["employee_id"]), str(node["physical_locker_id"]))
            group = groups.setdefault(
                key,
                {
                    "employee_id": receipt["employee_id"],
                    "physical_locker_id": node["physical_locker_id"],
                    "locker_id": node["locker_id"],
                    "locker_number": node.get("locker_number"),
                    "hall_id": node.get("hall_id"),
                    "gate_id": receipt.get("gate_id"),
                    "gate_signer_id": receipt.get("signer_id"),
                    "receipt_ids": [],
                    "raw_ranges": [],
                },
            )
            group["receipt_ids"].append(receipt["receipt_id"])
            group["raw_ranges"].append(window_from_doc(receipt))
            group["merged_ranges"] = merge_ranges(group["raw_ranges"])

        conflicts: list[dict[str, Any]] = []
        conflict_index = 0
        physical_nodes = {n["physical_locker_id"]: n for n in graph.get("nodes", [])}
        group_items = list(groups.values())
        for i, left in enumerate(group_items):
            for right in group_items[i + 1 :]:
                if left["employee_id"] != right["employee_id"]:
                    continue
                pa = left["physical_locker_id"]
                pb = right["physical_locker_id"]
                if not are_physical_lockers_mutex(graph, pa, pb):
                    continue
                for la, le in left["merged_ranges"]:
                    for ra, re_ in right["merged_ranges"]:
                        overlap = intersect_ranges((la, le), (ra, re_))
                        if overlap is None:
                            continue
                        auth_a = self._authorized_windows(case, left["locker_id"], pa, date, overlap)
                        auth_b = self._authorized_windows(case, right["locker_id"], pb, date, overlap)
                        # The beat must be inside a current grant for BOTH
                        # physical-cabinet sides.  Each list is already clipped
                        # to the actual overlap, so intersect the two grant
                        # coverages rather than trusting either side alone.
                        authorized = intersect_range_lists(auth_a, auth_b)
                        conflict_index += 1
                        cid = f"CF-{case['case_id']}-{conflict_index:02d}"
                        alias = self._case_alias(case, left["employee_id"])
                        roster_refs = sorted(
                            {
                                row_id
                                for receipt in valid_receipts
                                if receipt["receipt_id"] in set(left["receipt_ids"] + right["receipt_ids"])
                                for row_id in receipt.get("_matched_roster_rows", [])
                            }
                        )
                        conflicts.append(
                            {
                                "conflict_id": cid,
                                "case_id": case_id,
                                "date": date,
                                "employee_id": left["employee_id"],
                                "person_alias": alias,
                                "lockers": [
                                    {
                                        "side": "A",
                                        "locker_id": left["locker_id"],
                                        "physical_locker_id": pa,
                                        "locker_number": left.get("locker_number"),
                                        "hall_id": left.get("hall_id"),
                                        "gate_id": left.get("gate_id"),
                                        "gate_signer_id": left.get("gate_signer_id"),
                                        "receipt_ids": sorted(set(left["receipt_ids"])),
                                        "merged_windows": [list(w) for w in left["merged_ranges"]],
                                    },
                                    {
                                        "side": "B",
                                        "locker_id": right["locker_id"],
                                        "physical_locker_id": pb,
                                        "locker_number": right.get("locker_number"),
                                        "hall_id": right.get("hall_id"),
                                        "gate_id": right.get("gate_id"),
                                        "gate_signer_id": right.get("gate_signer_id"),
                                        "receipt_ids": sorted(set(right["receipt_ids"])),
                                        "merged_windows": [list(w) for w in right["merged_ranges"]],
                                    },
                                ],
                                "mutex_basis": {
                                    "graph_id": graph["graph_id"],
                                    "graph_version": graph.get("version"),
                                    "graph_digest": digest_obj(graph),
                                    "mutex_pair": [pa, pb],
                                    "workspace_evidence": graph.get("workspace_evidence", []),
                                },
                                "overlap_window": list(overlap),
                                "authorized_windows": [list(w) for w in authorized],
                                "authorized_beats": [
                                    beat
                                    for s, e in authorized
                                    for beat in range(int(s), int(e))
                                ],
                                "roster_row_ids": roster_refs,
                                "evidence_refs": sorted(
                                    {
                                        ref
                                        for side in (left, right)
                                        for ref in side["receipt_ids"]
                                    }
                                ),
                            }
                        )

        deadline_passed = (
            case.get("deadline_beat") is not None
            and as_of_beat is not None
            and int(as_of_beat) > int(case["deadline_beat"])
        )

        if missing_materials:
            status = "materials_required"
            reason_codes = ["materials_required"]
        elif unresolved:
            status = "mutex_not_established"
            reason_codes = ["locker_graph_unresolved"]
        elif not conflicts:
            status = "mutex_not_established"
            reason_codes = ["no_mutex_overlap"]
        elif deadline_passed:
            status = "deadline_passed"
            reason_codes = ["deadline_passed"]
        elif not any(c["authorized_windows"] for c in conflicts):
            status = "not_authorized"
            reason_codes = ["no_current_visibility_for_conflict_beat"]
        else:
            status = "ready"
            reason_codes = []

        signing = self._assessment_signing(case, method, conflicts)
        if status == "ready" and method == "witness" and not signing["ready"]:
            reason_codes.append("witness_absent")

        assessment = {
            "assessment_id": new_id("ASSESS"),
            "case_id": case_id,
            "at_beat": as_of_beat,
            "method": method,
            "graph_id": graph["graph_id"],
            "graph_digest": digest_obj(graph),
            "roster_id": roster.get("roster_id"),
            "status": status,
            "reason_codes": reason_codes,
            "conflicts": conflicts,
            "missing_materials": missing_materials,
            "unresolved_lockers": unresolved,
            "signing": signing,
            "evaluated_at": self.clock(),
        }
        case["assessment"] = assessment
        case["evaluations"].append(
            {
                "assessment_id": assessment["assessment_id"],
                "at_beat": as_of_beat,
                "method": method,
                "status": status,
                "reason_codes": reason_codes,
                "conflict_count": len(conflicts),
                "graph_id": graph["graph_id"],
            }
        )
        if persist:
            self._save()
            self._event(
                "case_assessed",
                case_id=case_id,
                status=status,
                method=method,
                conflict_count=len(conflicts),
                authorized_conflict_count=sum(1 for c in conflicts if c["authorized_windows"]),
                reason_codes=reason_codes,
            )
        return assessment

    # ------------------------------------------------------------- attestation

    def _select_authorized_conflict(self, assessment: dict[str, Any], conflict_id: str | None = None) -> dict[str, Any]:
        candidates = [c for c in assessment.get("conflicts", []) if c.get("authorized_windows")]
        if conflict_id is not None:
            for c in assessment["conflicts"]:
                if c["conflict_id"] == conflict_id:
                    if not c.get("authorized_windows"):
                        raise AttestationNotReady("not_authorized", assessment=assessment)
                    return c
            raise DisputeError(f"unknown conflict {conflict_id!r}")
        if not candidates:
            code = assessment.get("reason_codes", ["not_authorized"])[0]
            raise AttestationNotReady(code, assessment=assessment)
        return candidates[0]

    def issue_witness_letter(
        self,
        case_id: str,
        *,
        witness_id: str | None = None,
        as_of_beat: int | None = None,
        conflict_id: str | None = None,
    ) -> dict[str, Any]:
        assessment = self.evaluate_case(case_id, method="witness", as_of_beat=as_of_beat)
        if assessment["status"] != "ready" or not assessment["signing"]["ready"]:
            code = assessment["reason_codes"][-1] if assessment["reason_codes"] else "witness_absent"
            raise AttestationNotReady(code, assessment=assessment)
        case = self.get_case(case_id)
        conflict = self._select_authorized_conflict(assessment, conflict_id)
        wid = witness_id or assessment["signing"]["signer_id"]
        if not wid or wid not in self.sealers:
            raise AttestationNotReady("witness_absent", "no available common witness signing key")
        window = conflict["authorized_windows"][0]
        letter = {
            "schema": LETTER_SCHEMA,
            "id": new_id("WCL"),
            "letter_id": None,  # replaced after id generation below
            "case_id": case_id,
            "conflict_id": conflict["conflict_id"],
            "audience": "traceable_repost_notice",
            "date": conflict["date"],
            "window": {"start_beat": window[0], "end_beat": window[1]},
            "beat": conflict["authorized_beats"][0] if conflict["authorized_beats"] else window[0],
            "person_alias": conflict["person_alias"],
            "lockers": [
                {
                    "side": side["side"],
                    "locker_id": side["locker_id"],
                    "physical_locker_id": side["physical_locker_id"],
                    "locker_number": side.get("locker_number"),
                }
                for side in conflict["lockers"]
            ],
            "mutex_basis": conflict["mutex_basis"],
            "trace_refs": {
                "roster_id": assessment["roster_id"],
                "receipt_ids": conflict["evidence_refs"],
                "assessment_digest": digest_obj(
                    {k: assessment[k] for k in ("case_id", "graph_digest", "conflicts")}
                ),
            },
            "issuer_role": "common_recognized_witness",
            "signer_id": wid,
            "issued_at_beat": as_of_beat,
            "minimal_fields": True,
            "redaction": ["employee_id", "other_dates", "other_beats", "gate_raw_intervals"],
        }
        letter["letter_id"] = letter["id"]
        sign_signed_record(letter, self.sealers[wid])
        self.state["letters"][letter["letter_id"]] = letter
        case["attestation"]["witness_letter_id"] = letter["letter_id"]
        self._save()
        self._event(
            "witness_letter_issued",
            case_id=case_id,
            letter_id=letter["letter_id"],
            witness_id=wid,
            conflict_id=conflict["conflict_id"],
            beat=letter["beat"],
        )
        return letter

    def issue_short_coupons(
        self,
        case_id: str,
        *,
        as_of_beat: int | None = None,
        conflict_id: str | None = None,
        package_id: str | None = None,
    ) -> dict[str, Any]:
        assessment = self.evaluate_case(case_id, method="coupons", as_of_beat=as_of_beat)
        if assessment["status"] != "ready" or not assessment["signing"]["ready"]:
            code = assessment["reason_codes"][-1] if assessment["reason_codes"] else "coupon_package_missing"
            raise AttestationNotReady(code, assessment=assessment)
        case = self.get_case(case_id)
        conflict = self._select_authorized_conflict(assessment, conflict_id)
        window = conflict["authorized_windows"][0]
        pair_id = f"PAIR-{case_id}-{conflict['conflict_id']}-B{window[0]}"
        coupons: list[dict[str, Any]] = []
        for side in conflict["lockers"]:
            source_receipt_id = side["receipt_ids"][0]
            for candidate_id in side["receipt_ids"]:
                candidate = self.state["receipts"][candidate_id]
                candidate_window = window_from_doc(candidate)
                if candidate_window is not None and intersect_ranges(tuple(window), candidate_window) is not None:
                    source_receipt_id = candidate_id
                    break
            receipt = self.state["receipts"][source_receipt_id]
            gate_signer_id = side.get("gate_signer_id") or receipt.get("signer_id")
            if gate_signer_id not in self.sealers:
                raise AttestationNotReady("coupon_package_missing", f"gate signer {gate_signer_id} unavailable")
            coupon_id = f"SC-{case_id}-{side['side']}-{secrets.token_hex(4)}"
            coupon = {
                "schema": COUPON_SCHEMA,
                "id": coupon_id,
                "coupon_id": coupon_id,
                "package_pair_id": pair_id,
                "case_id": case_id,
                "conflict_id": conflict["conflict_id"],
                "side": side["side"],
                "audience": case["requester_id"],
                "date": conflict["date"],
                "window": {"start_beat": window[0], "end_beat": window[1]},
                "beat": conflict["authorized_beats"][0] if conflict["authorized_beats"] else window[0],
                "person_alias": conflict["person_alias"],
                "locker": {
                    "locker_id": side["locker_id"],
                    "physical_locker_id": side["physical_locker_id"],
                    "locker_number": side.get("locker_number"),
                    "hall_id": side.get("hall_id"),
                    "gate_id": side.get("gate_id"),
                },
                "source": {
                    "receipt_id": source_receipt_id,
                    "receipt_digest": digest_obj(
                        {k: v for k, v in receipt.items() if k != "signature"}
                    ),
                },
                "gate_signer_id": gate_signer_id,
                "issued_at_beat": as_of_beat,
                "clipped_to_authorized_window": True,
            }
            sign_signed_record(coupon, self.sealers[gate_signer_id])
            coupons.append(coupon)

        pid = package_id or new_id("PKG")
        package = {
            "schema": PACKAGE_SCHEMA,
            "id": pid,
            "package_id": pid,
            "package_pair_id": pair_id,
            "case_id": case_id,
            "conflict_id": conflict["conflict_id"],
            "requester_id": case["requester_id"],
            "authorized_scope": {
                "date": conflict["date"],
                "windows": [
                    {
                        "locker_id": side["locker_id"],
                        "physical_locker_id": side["physical_locker_id"],
                        "start_beat": window[0],
                        "end_beat": window[1],
                    }
                    for side in conflict["lockers"]
                ],
                "beats": conflict["authorized_beats"],
            },
            "coupons": coupons,
            "created_at_beat": as_of_beat,
            "delivery_rule": "only the two authorized-range matching coupons",
        }
        self.state["packages"][pid] = package
        case["attestation"]["coupon_package_id"] = pid
        self._save()
        self._event(
            "short_coupons_issued",
            case_id=case_id,
            package_id=pid,
            pair_id=pair_id,
            coupon_ids=[c["coupon_id"] for c in coupons],
            beat=package["authorized_scope"]["beats"][0] if package["authorized_scope"]["beats"] else None,
        )
        return package

    # -------------------------------------------------------------- dispatch

    def safe_rejection_receipt(
        self,
        case: dict[str, Any],
        assessment: dict[str, Any],
        *,
        reason_code: str | None = None,
        as_of_beat: int | None = None,
    ) -> dict[str, Any]:
        code = reason_code or (assessment.get("reason_codes") or ["not_authorized"])[0]
        if code in ("no_current_visibility_for_conflict_beat",):
            code = "not_authorized"
        if code in ("no_mutex_overlap", "locker_graph_unresolved"):
            code = "mutex_not_established"
        receipt = {
            "schema": REJECTION_SCHEMA,
            "id": new_id("RR"),
            "receipt_id": None,
            "case_id": case["case_id"],
            "requester_id": case["requester_id"],
            "status": "not_dispatched",
            "reason_code": code,
            "message": SAFE_REJECTION_MESSAGES.get(code, SAFE_REJECTION_MESSAGES["not_authorized"]),
            "issued_at": self.clock(),
            "redaction": "No disputed beat, overlap interval, raw time, locker conflict detail, or absolute employee identifier is included.",
        }
        receipt["receipt_id"] = receipt["id"]
        if code == "materials_required":
            receipt["required_materials"] = ["verified_gate_return_receipt_for_each_scheduled_locker_assignment"]
        sign_signed_record(receipt, self.sealers["appeal-desk"])
        return receipt

    def _load_attestation(self, case: dict[str, Any], method: str) -> tuple[dict[str, Any] | None, str | None]:
        if method == "witness":
            lid = case.get("attestation", {}).get("witness_letter_id")
            if not lid:
                return None, "witness_letter_missing"
            letter = self.state["letters"].get(lid)
            if letter is None:
                return None, "witness_letter_missing"
            try:
                verify_signed_record(letter, self.sealers)
            except DisputeError:
                return None, "attestation_invalid"
            return letter, None
        pid = case.get("attestation", {}).get("coupon_package_id")
        if not pid:
            return None, "coupon_package_missing"
        package = self.state["packages"].get(pid)
        if package is None:
            return None, "coupon_package_missing"
        check = verify_coupon_package(package, self.sealers)
        if not check["valid"]:
            return None, "attestation_invalid"
        return package, None

    def dispatch_case(
        self,
        case_id: str,
        *,
        method: str | None = None,
        recipient_id: str | None = None,
        as_of_beat: int | None = None,
        conflict_id: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        case = self.get_case(case_id)
        method = method or case.get("preferred_method", "witness")
        assessment = self.evaluate_case(case_id, method=method, as_of_beat=as_of_beat)
        recipient = recipient_id or case.get("recipient_id") or case["requester_id"]

        blocked_code: str | None = None
        if assessment["status"] != "ready":
            blocked_code = assessment["reason_codes"][-1] if assessment["reason_codes"] else assessment["status"]
        elif method == "witness" and not assessment["signing"]["ready"]:
            blocked_code = "witness_absent"
        else:
            attestation, attestation_error = self._load_attestation(case, method)
            if attestation_error:
                blocked_code = attestation_error
            else:
                conflict = self._select_authorized_conflict(assessment, conflict_id)
                expected_window = conflict["authorized_windows"][0]
                if method == "witness":
                    if (
                        attestation.get("case_id") != case_id
                        or attestation.get("conflict_id") != conflict["conflict_id"]
                        or tuple(attestation.get("window", {}).values()) != tuple(expected_window)
                    ):
                        blocked_code = "attestation_stale"
                else:
                    scope_windows = attestation.get("authorized_scope", {}).get("windows", [])
                    scope_matches = any(
                        (int(w["start_beat"]), int(w["end_beat"])) == tuple(expected_window)
                        for w in scope_windows
                    )
                    scope_within_authorization = all(
                        int(w["start_beat"]) >= expected_window[0] and int(w["end_beat"]) <= expected_window[1]
                        for w in scope_windows
                    )
                    if attestation.get("case_id") != case_id or not scope_matches or not scope_within_authorization:
                        blocked_code = "attestation_stale"

        if blocked_code is not None:
            rejection = self.safe_rejection_receipt(case, assessment, reason_code=blocked_code, as_of_beat=as_of_beat)
            self.state.setdefault("rejection_receipts", []).append(rejection)
            self._save()
            result = {
                "sent": False,
                "dry_run": dry_run,
                "case_id": case_id,
                "method": method,
                "recipient_id": recipient,
                "status": assessment["status"],
                "reason_code": rejection["reason_code"],
                "internal_reason_code": blocked_code,
                "rejection_receipt": rejection,
                "outbox_paths": [],
            }
            self._event(
                "dispatch_blocked",
                case_id=case_id,
                method=method,
                recipient_id=recipient,
                reason_code=blocked_code,
            )
            return result

        conflict = self._select_authorized_conflict(assessment, conflict_id)
        attestation, _ = self._load_attestation(case, method)
        assert attestation is not None
        notice_id = new_id("RN")
        notice = {
            "schema": NOTICE_SCHEMA,
            "id": notice_id,
            "notice_id": notice_id,
            "case_id": case_id,
            "conflict_id": conflict["conflict_id"],
            "method": method,
            "recipient_id": recipient,
            "requester_id": case["requester_id"],
            "date": conflict["date"],
            "window": {
                "start_beat": conflict["authorized_windows"][0][0],
                "end_beat": conflict["authorized_windows"][0][1],
            },
            "beat": conflict["authorized_beats"][0] if conflict["authorized_beats"] else conflict["authorized_windows"][0][0],
            "person_alias": conflict["person_alias"],
            "lockers": [
                {
                    "side": side["side"],
                    "locker_id": side["locker_id"],
                    "physical_locker_id": side["physical_locker_id"],
                    "locker_number": side.get("locker_number"),
                }
                for side in conflict["lockers"]
            ],
            "mutex_basis": conflict["mutex_basis"],
            "attestation": attestation,
            "dispatch_checks": {
                "current_grants_checked": True,
                "both_locker_grants_cover_beat": True,
                "deadline_checked": case.get("deadline_beat") is None
                or (as_of_beat is not None and int(as_of_beat) <= int(case["deadline_beat"])),
                "signing_verified": True,
            },
        }
        sign_signed_record(notice, self.sealers["appeal-desk"])

        if dry_run:
            return {
                "sent": False,
                "dry_run": True,
                "case_id": case_id,
                "method": method,
                "recipient_id": recipient,
                "would_send_notice": notice,
                "outbox_paths": [],
            }

        recipient_dir = self.outbox_root / Path(recipient).name
        recipient_dir.mkdir(parents=True, exist_ok=True)
        path = recipient_dir / f"{notice_id}.json"
        atomic_write_json(path, notice)
        self.state["notices"][notice_id] = notice
        self.state["dispatches"].append(
            {
                "notice_id": notice_id,
                "case_id": case_id,
                "method": method,
                "recipient_id": recipient,
                "path": str(path),
                "sent_at": self.clock(),
                "beat": notice["beat"],
            }
        )
        case["notice_ids"].append(notice_id)
        case["status"] = "notice_sent"
        self._save()
        self._event(
            "repost_notice_dispatched",
            notice_id=notice_id,
            case_id=case_id,
            method=method,
            recipient_id=recipient,
            path=str(path),
            beat=notice["beat"],
        )
        return {
            "sent": True,
            "dry_run": False,
            "case_id": case_id,
            "method": method,
            "recipient_id": recipient,
            "notice_id": notice_id,
            "path": str(path),
            "notice": notice,
            "outbox_paths": [str(path)],
        }

    def export_attestation(self, case_id: str, method: str, destination: str | Path) -> dict[str, Any]:
        case = self.get_case(case_id)
        artifact, error = self._load_attestation(case, method)
        if error:
            raise DisputeError(error)
        dest = Path(destination)
        if dest.is_dir():
            name = artifact.get("letter_id") or artifact.get("package_id") or "attestation.json"
            dest = dest / f"{method}-{name}.json"
        atomic_write_json(dest, artifact)
        return {"path": str(dest), "digest": digest_obj(artifact), "method": method}


# ------------------------------------------------------- external verification

def verify_coupon_package(package: Mapping[str, Any], sealers: Mapping[str, TestSealer]) -> dict[str, Any]:
    if package.get("schema") != PACKAGE_SCHEMA:
        raise DisputeError("not a short-coupon package")
    coupons = package.get("coupons")
    if not isinstance(coupons, list) or len(coupons) != 2:
        return {"valid": False, "reason": "package must contain exactly two coupons", "coupons": []}

    coupon_checks: list[dict[str, Any]] = []
    for coupon in coupons:
        try:
            payload = verify_signed_record(coupon, sealers)
            coupon_checks.append(
                {
                    "coupon_id": coupon.get("coupon_id"),
                    "signer_id": coupon.get("gate_signer_id") or payload.get("signer_id"),
                    "signature_valid": True,
                }
            )
        except DisputeError as e:
            coupon_checks.append({"coupon_id": coupon.get("coupon_id"), "signature_valid": False, "error": str(e)})

    pair_keys = {"package_pair_id", "case_id", "date", "person_alias"}
    consistent = all(c.get(k) == coupons[0].get(k) for c in coupons[1:] for k in pair_keys)
    windows = [window_from_doc(c) for c in coupons]
    overlap = intersect_ranges(windows[0], windows[1]) if all(w is not None for w in windows) else None
    scope = package.get("authorized_scope", {})
    scope_window = None
    if isinstance(scope.get("windows"), list) and scope["windows"]:
        sw = scope["windows"][0]
        scope_window = (int(sw["start_beat"]), int(sw["end_beat"]))

    valid = (
        all(c["signature_valid"] for c in coupon_checks)
        and consistent
        and overlap is not None
        and (scope_window is None or overlap == scope_window)
    )
    return {
        "valid": valid,
        "reason": None if valid else "coupon signatures, pairing, or window checks failed",
        "coupons": coupon_checks,
        "same_person_alias": coupons[0].get("person_alias") if consistent else None,
        "overlap_window": list(overlap) if overlap else None,
        "pair_id": coupons[0].get("package_pair_id"),
    }


def check_coupon_delivery(
    package: Mapping[str, Any],
    sealers: Mapping[str, TestSealer],
    graph: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    check = verify_coupon_package(package, sealers)
    graph_checks: list[dict[str, Any]] = []
    mutex_confirmed = False
    if graph is not None and check["valid"]:
        nodes = [c.get("locker", {}) for c in package.get("coupons", [])]
        resolved = []
        for locker in nodes:
            node = graph_node(graph, str(locker.get("locker_id")))
            ok = node is not None and node.get("physical_locker_id") == locker.get("physical_locker_id")
            resolved.append(ok)
            graph_checks.append(
                {
                    "locker_id": locker.get("locker_id"),
                    "physical_locker_id": locker.get("physical_locker_id"),
                    "resolved_in_graph": ok,
                }
            )
        if len(resolved) == 2 and all(resolved):
            mutex_confirmed = are_physical_lockers_mutex(
                graph,
                nodes[0].get("physical_locker_id"),
                nodes[1].get("physical_locker_id"),
            )
            check["mutex_pair"] = [nodes[0].get("physical_locker_id"), nodes[1].get("physical_locker_id")]
    check["graph_checks"] = graph_checks
    check["mutex_confirmed"] = mutex_confirmed if graph is not None else None
    check["valid"] = bool(check["valid"] and (graph is None or mutex_confirmed))
    return check


def check_witness_letter(
    letter: Mapping[str, Any],
    sealers: Mapping[str, TestSealer],
    graph: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        payload = verify_signed_record(letter, sealers)
        signature_valid = True
        signature_error = None
    except DisputeError as e:
        payload = {}
        signature_valid = False
        signature_error = str(e)

    graph_checks: list[dict[str, Any]] = []
    mutex_confirmed = False
    if graph is not None and signature_valid:
        for locker in letter.get("lockers", []):
            node = graph_node(graph, str(locker.get("locker_id")))
            ok = node is not None and node.get("physical_locker_id") == locker.get("physical_locker_id")
            graph_checks.append({"locker_id": locker.get("locker_id"), "resolved_in_graph": ok})
        if len(letter.get("lockers", [])) == 2 and all(x["resolved_in_graph"] for x in graph_checks):
            mutex_confirmed = are_physical_lockers_mutex(
                graph,
                letter["lockers"][0].get("physical_locker_id"),
                letter["lockers"][1].get("physical_locker_id"),
            )

    window = window_from_doc(letter)
    return {
        "valid": signature_valid and (graph is None or mutex_confirmed),
        "signature_valid": signature_valid,
        "signature_error": signature_error,
        "signer_id": payload.get("signer_id") or letter.get("signer_id"),
        "person_alias": letter.get("person_alias"),
        "window": list(window) if window else None,
        "beat": letter.get("beat"),
        "graph_checks": graph_checks,
        "mutex_confirmed": mutex_confirmed if graph is not None else None,
    }


def find_leaked_values(obj: Any, forbidden: Iterable[Any]) -> list[str]:
    """Return forbidden scalar values present anywhere in a JSON-like object."""
    forbidden_strings = {str(v) for v in forbidden}
    hits: list[str] = []

    def walk(value: Any, path: str = "$") -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, f"{path}.{k}")
        elif isinstance(value, list):
            for i, v in enumerate(value):
                walk(v, f"{path}[{i}]")
        else:
            text = str(value)
            if text in forbidden_strings:
                hits.append(f"{path}={text}")
            for token in forbidden_strings:
                if token and token in text and text != token:
                    hits.append(f"{path}:contains:{token}")

    walk(obj)
    return sorted(set(hits))

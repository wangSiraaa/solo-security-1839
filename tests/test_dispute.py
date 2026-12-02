from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from duty_tape.dispute import (
    AttestationNotReady,
    DisputeDesk,
    check_coupon_delivery,
    check_witness_letter,
    find_leaked_values,
    sign_signed_record,
    verify_signed_record,
)
from duty_tape.dispute_scenario import (
    DATE,
    EMPLOYEE_ID,
    FIXED_NOW,
    GATE_A_SIGNER,
    GATE_B_SIGNER,
    FIELD_MAP_SIGNER,
    DUTY_OFFICE_SIGNER,
    OLD_GRAPH_ID,
    OTHER_REQUESTER_ID,
    PRIVACY_CASE_ID,
    REQUESTER_ID,
    RESTORED_GRAPH_ID,
    ROSTER_SCHEMA,
    WITNESS_ID,
    build_standard_world,
    gate_receipt,
    restored_nonmutex_graph,
    same_display_name_graph,
)


class DisputeWorkflowTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def desk(self, path: Path) -> DisputeDesk:
        return DisputeDesk(path, clock=lambda: FIXED_NOW)

    def test_normal_case_sends_only_authorized_beat_witness_letter(self) -> None:
        world = build_standard_world(self.root / "normal-witness")
        desk = world["desk"]

        assessment = desk.evaluate_case(world["case_id"], method="witness", as_of_beat=5)
        self.assertEqual(assessment["status"], "ready", assessment)
        self.assertEqual(len(assessment["conflicts"]), 1)
        conflict = assessment["conflicts"][0]

        # Full receipt overlap is beats 3..4 in inclusive label terms, i.e.
        # half-open [3,5).  The grant is only the third-beat slot [3,4).
        self.assertEqual(conflict["overlap_window"], [3, 5])
        self.assertEqual(conflict["authorized_windows"], [[3, 4]])
        self.assertEqual(conflict["authorized_beats"], [3])
        self.assertEqual(conflict["person_alias"].startswith("ALIAS-"), True)
        # The duplicate A slip was merged, not counted as a second presence.
        self.assertEqual(len(conflict["lockers"][0]["receipt_ids"]), 2)
        self.assertEqual(conflict["lockers"][0]["merged_windows"], [[1, 5]])
        self.assertEqual(conflict["lockers"][1]["merged_windows"], [[3, 6]])

        letter = desk.issue_witness_letter(world["case_id"], as_of_beat=5)
        evidence = desk.evidence_for_case(world["case_id"], conflict["conflict_id"])
        self.assertEqual(
            set(evidence["supporting_receipt_ids"]),
            {"GR-JIA-A-001", "GR-JIA-A-001-DUP", "GR-YI-B-001"},
        )
        for receipt in evidence["supporting_receipts"]:
            verify_signed_record(receipt, desk.sealers)
        external_check = check_witness_letter(
            letter,
            {WITNESS_ID: desk.sealers[WITNESS_ID]},
            world["graph"],
        )
        self.assertTrue(external_check["valid"], external_check)
        self.assertEqual(external_check["window"], [3, 4])
        self.assertTrue(external_check["mutex_confirmed"])

        result = desk.dispatch_case(world["case_id"], method="witness", as_of_beat=5)
        self.assertTrue(result["sent"], result)
        notice = result["notice"]
        self.assertEqual(notice["beat"], 3)
        self.assertEqual(notice["window"], {"start_beat": 3, "end_beat": 4})
        self.assertEqual(notice["person_alias"], conflict["person_alias"])

        # The dispatch notice itself is signed by the appeal desk.
        verify_signed_record(notice, desk.sealers)

        serialized = json.dumps(notice, ensure_ascii=False)
        self.assertNotIn(EMPLOYEE_ID, serialized)
        self.assertNotIn(f"{DATE}T01:00:00", serialized)
        self.assertNotIn(f"{DATE}T05:00:00", serialized)
        self.assertEqual(
            find_leaked_values(notice, [EMPLOYEE_ID, f"{DATE}T01:00:00+00:00"]),
            [],
        )
        outbox_files = list((world["desk_root"] / "outbox").rglob("*.json"))
        self.assertEqual(len(outbox_files), 1)
        on_disk = json.loads(outbox_files[0].read_text(encoding="utf-8"))
        self.assertEqual(on_disk["beat"], 3)

        # Reopen the program from disk and verify the hash chain and case.
        reopened_desk = self.desk(world["desk_root"])
        self.assertTrue(reopened_desk.verify_ledger()["valid"])
        reopened_case = reopened_desk.get_case(world["case_id"])
        self.assertEqual(reopened_case["notice_ids"], [notice["notice_id"]])
        self.assertIn(letter["letter_id"], reopened_case["attestation"]["witness_letter_id"])

    def test_coupon_method_delivers_two_verifiable_authorized_stubs(self) -> None:
        world = build_standard_world(self.root / "normal-coupons")
        desk = world["desk"]

        before = desk.dispatch_case(world["case_id"], method="coupons", as_of_beat=5)
        self.assertFalse(before["sent"])
        self.assertEqual(before["reason_code"], "coupon_package_missing")
        self.assertEqual(before["outbox_paths"], [])
        self.assertEqual(
            find_leaked_values(before["rejection_receipt"], [EMPLOYEE_ID, f"{DATE}T03:00"]),
            [],
        )

        package = desk.issue_short_coupons(world["case_id"], as_of_beat=5)
        self.assertEqual(len(package["coupons"]), 2)
        check = check_coupon_delivery(
            package,
            {
                GATE_A_SIGNER: desk.sealers[GATE_A_SIGNER],
                GATE_B_SIGNER: desk.sealers[GATE_B_SIGNER],
            },
            world["graph"],
        )
        self.assertTrue(check["valid"], check)
        self.assertTrue(all(c["signature_valid"] for c in check["coupons"]))
        self.assertEqual(check["overlap_window"], [3, 4])
        self.assertEqual(check["same_person_alias"], package["coupons"][0]["person_alias"])
        self.assertTrue(check["mutex_confirmed"])
        self.assertEqual(package["package_pair_id"], package["coupons"][1]["package_pair_id"])

        delivered = world["base"] / "external-hall" / "coupon-package.json"
        exported = desk.export_attestation(world["case_id"], "coupons", delivered)
        loaded = json.loads(Path(exported["path"]).read_text(encoding="utf-8"))
        fresh_check = check_coupon_delivery(
            loaded,
            {
                GATE_A_SIGNER: desk.sealers[GATE_A_SIGNER],
                GATE_B_SIGNER: desk.sealers[GATE_B_SIGNER],
            },
            json.loads(world["external_graph_path"].read_text(encoding="utf-8")),
        )
        self.assertTrue(fresh_check["valid"], fresh_check)

        result = desk.dispatch_case(
            world["case_id"],
            method="coupons",
            recipient_id=REQUESTER_ID,
            as_of_beat=5,
        )
        self.assertTrue(result["sent"], result)
        self.assertEqual(len(result["notice"]["attestation"]["coupons"]), 2)
        serialized = json.dumps(result["notice"], ensure_ascii=False)
        self.assertNotIn(EMPLOYEE_ID, serialized)
        # Clipped coupons must not carry the unreleased outer beats.
        self.assertNotIn('"start_beat": 1', serialized)
        self.assertNotIn('"end_beat": 6', serialized)

    def test_witness_temporary_absence_holds_the_beat(self) -> None:
        world = build_standard_world(self.root / "witness-absent", witness_state="absent")
        desk = world["desk"]
        assessment = desk.evaluate_case(world["case_id"], method="witness", as_of_beat=5)
        self.assertEqual(assessment["status"], "ready")
        self.assertFalse(assessment["signing"]["ready"])
        self.assertEqual(assessment["signing"]["signer_id"], WITNESS_ID)

        with self.assertRaises(AttestationNotReady) as ctx:
            desk.issue_witness_letter(world["case_id"], as_of_beat=5)
        self.assertEqual(ctx.exception.reason_code, "witness_absent")

        result = desk.dispatch_case(world["case_id"], method="witness", as_of_beat=5)
        self.assertFalse(result["sent"])
        self.assertEqual(result["reason_code"], "witness_absent")
        self.assertEqual(list((world["desk_root"] / "outbox").rglob("*.json")), [])
        rejection_text = json.dumps(result["rejection_receipt"], ensure_ascii=False)
        self.assertNotIn(EMPLOYEE_ID, rejection_text)
        self.assertNotIn(f"{DATE}T03:00", rejection_text)

    def test_scheduled_shift_without_real_receipt_only_requests_materials(self) -> None:
        world = build_standard_world(
            self.root / "missing-receipt",
            case_id="CASE-MISSING-0002",
            include_receipts=("A",),
        )
        desk = world["desk"]
        assessment = desk.evaluate_case(world["case_id"], as_of_beat=5)
        self.assertEqual(assessment["status"], "materials_required")
        self.assertTrue(
            any(m["kind"] == "scheduled_without_real_arrival" and m["row_id"] == "DUTY-B-BEATS-3-5"
                for m in assessment["missing_materials"])
        )

        result = desk.dispatch_case(world["case_id"], as_of_beat=5)
        self.assertFalse(result["sent"])
        self.assertEqual(result["reason_code"], "materials_required")
        self.assertIn("verified_gate_return_receipt", result["rejection_receipt"]["required_materials"][0])
        self.assertEqual(list((world["desk_root"] / "outbox").rglob("*.json")), [])
        # The public materials receipt must not leak the scheduled overlap time.
        self.assertEqual(
            find_leaked_values(
                result["rejection_receipt"],
                [EMPLOYEE_ID, f"{DATE}T03:00:00+00:00", "DUTY-B-BEATS-3-5"],
            ),
            [],
        )

    def test_restored_graph_mapping_to_nonmutex_third_locker_blocks_reopen_notice(self) -> None:
        world = build_standard_world(self.root / "restored-graph")
        desk = world["desk"]
        letter = desk.issue_witness_letter(world["case_id"], as_of_beat=5)
        first = desk.dispatch_case(world["case_id"], method="witness", as_of_beat=5)
        self.assertTrue(first["sent"], first)

        restored = restored_nonmutex_graph()
        sign_signed_record(restored, desk.sealers[FIELD_MAP_SIGNER])
        desk.ingest_graph(restored)
        desk.reopen_case(
            world["case_id"],
            reason="收到真实恢复柜表，原乙柜编号已指向不互斥第三柜",
            graph_id=RESTORED_GRAPH_ID,
            as_of_beat=9,
        )

        reassessed = desk.evaluate_case(world["case_id"], method="witness", as_of_beat=9)
        self.assertEqual(reassessed["status"], "mutex_not_established")
        self.assertEqual(reassessed["conflicts"], [])

        blocked = desk.dispatch_case(world["case_id"], method="witness", as_of_beat=9)
        self.assertFalse(blocked["sent"])
        self.assertEqual(blocked["rejection_receipt"]["reason_code"], "mutex_not_established")
        self.assertEqual(len(desk.state["notices"]), 1)
        self.assertEqual(len(list((world["desk_root"] / "outbox").rglob("*.json"))), 1)
        # The old signed letter and old notice remain immutable audit facts.
        self.assertIn(letter["letter_id"], desk.state["letters"])
        self.assertEqual(desk.state["active_graph_id"], RESTORED_GRAPH_ID)

    def test_withdrawing_b_grant_after_issued_letter_cannot_send_under_old_permission(self) -> None:
        world = build_standard_world(self.root / "revoked-grant", deadline_beat=20)
        desk = world["desk"]
        desk.issue_witness_letter(world["case_id"], as_of_beat=5)
        first = desk.dispatch_case(world["case_id"], method="witness", as_of_beat=5)
        self.assertTrue(first["sent"], first)
        self.assertEqual(len(desk.state["dispatches"]), 1)

        assert world["grant_b_id"]
        desk.revoke_access_grant(world["grant_b_id"], reason="单撤申诉方的乙柜查看权")
        desk.reopen_case(
            world["case_id"],
            reason="柜图回取先前一版；乙柜查看权已单独撤销",
            graph_id=OLD_GRAPH_ID,
            as_of_beat=10,
        )

        blocked = desk.dispatch_case(world["case_id"], method="witness", as_of_beat=10)
        self.assertFalse(blocked["sent"])
        self.assertEqual(blocked["reason_code"], "not_authorized")
        self.assertEqual(blocked["rejection_receipt"]["reason_code"], "not_authorized")
        self.assertEqual(len(desk.state["dispatches"]), 1)
        self.assertEqual(len(list((world["desk_root"] / "outbox").rglob("*.json"))), 1)
        rejection_json = json.dumps(blocked["rejection_receipt"], ensure_ascii=False)
        self.assertNotIn(EMPLOYEE_ID, rejection_json)
        self.assertNotIn(f"{DATE}T03:00", rejection_json)
        self.assertNotIn("ALIAS-", rejection_json)

    def test_unauthorized_party_rejection_does_not_reveal_undisclosed_time(self) -> None:
        world = build_standard_world(
            self.root / "privacy",
            case_id=PRIVACY_CASE_ID,
            requester_id=OTHER_REQUESTER_ID,
            grant_sides=(),
            witness_state="present",
        )
        desk = world["desk"]
        assessment = desk.evaluate_case(PRIVACY_CASE_ID, method="witness", as_of_beat=5)
        # The trusted desk still finds the full internal overlap...
        self.assertEqual(assessment["status"], "not_authorized")
        self.assertEqual(assessment["conflicts"][0]["overlap_window"], [3, 5])
        self.assertEqual(assessment["conflicts"][0]["authorized_windows"], [])

        result = desk.dispatch_case(PRIVACY_CASE_ID, method="witness", as_of_beat=5)
        self.assertFalse(result["sent"])
        receipt = result["rejection_receipt"]
        verify_signed_record(receipt, desk.sealers)
        self.assertEqual(receipt["reason_code"], "not_authorized")
        raw = json.dumps(receipt, ensure_ascii=False)
        for secret in (EMPLOYEE_ID, f"{DATE}T03:00", f"{DATE}T04:00", "ALIAS-", "PHYS-YI-B1"):
            self.assertNotIn(secret, raw)
        self.assertEqual(find_leaked_values(receipt, [EMPLOYEE_ID, f"{DATE}T03:00:00+00:00"]), [])

    def test_same_locker_display_name_does_not_merge_distinct_physical_cabinets(self) -> None:
        world = build_standard_world(self.root / "same-name")
        desk = world["desk"]
        graph = same_display_name_graph()
        sign_signed_record(graph, desk.sealers[FIELD_MAP_SIGNER])
        desk.ingest_graph(graph)

        locker_a = "L-ALPHA-1"
        locker_b = "L-BETA-1"
        same_name_roster = {
            "schema": ROSTER_SCHEMA,
            "roster_id": "ROSTER-SAMENAME",
            "date": DATE,
            "issued_by": "duty-office",
            "rows": [
                {"row_id": "SN-R-A", "date": DATE, "employee_id": EMPLOYEE_ID, "locker_id": locker_a, "first_beat": 1, "last_beat": 4},
                {"row_id": "SN-R-B", "date": DATE, "employee_id": EMPLOYEE_ID, "locker_id": locker_b, "first_beat": 3, "last_beat": 5},
            ],
        }
        sign_signed_record(same_name_roster, desk.sealers[DUTY_OFFICE_SIGNER])
        desk.ingest_roster(same_name_roster)
        for locker_id, signer, gate, first, last in (
            (locker_a, GATE_A_SIGNER, "GATE-ALPHA", 1, 4),
            (locker_b, GATE_B_SIGNER, "GATE-BETA", 3, 5),
        ):
            receipt = gate_receipt(
                receipt_id=f"GR-SAMENAME-{locker_id}",
                signer_id=signer,
                hall_id="HALL-X",
                gate_id=gate,
                locker_id=locker_id,
                first_beat=first,
                last_beat=last,
            )
            sign_signed_record(receipt, desk.sealers[signer])
            desk.ingest_receipt(receipt)

        desk.add_access_grant(
            requester_id=REQUESTER_ID,
            locker_id=locker_a,
            date=DATE,
            first_beat=3,
            last_beat=3,
        )
        desk.add_access_grant(
            requester_id=REQUESTER_ID,
            locker_id=locker_b,
            date=DATE,
            first_beat=3,
            last_beat=3,
        )
        desk.submit_appeal(
            case_id="CASE-SAMENAME-0004",
            requester_id=REQUESTER_ID,
            date=DATE,
            locker_ids=[locker_a, locker_b],
            deadline_beat=8,
            submitted_beat=5,
            witness_id=WITNESS_ID,
        )
        assessment = desk.evaluate_case("CASE-SAMENAME-0004", as_of_beat=5)
        self.assertEqual(assessment["status"], "mutex_not_established")
        self.assertEqual(assessment["conflicts"], [])

    def test_deadline_blocks_dispatch(self) -> None:
        world = build_standard_world(self.root / "deadline", deadline_beat=6)
        desk = world["desk"]
        assessment = desk.evaluate_case(world["case_id"], as_of_beat=7)
        self.assertEqual(assessment["status"], "deadline_passed")
        result = desk.dispatch_case(world["case_id"], as_of_beat=7)
        self.assertFalse(result["sent"])
        self.assertEqual(result["rejection_receipt"]["reason_code"], "deadline_passed")

    def test_tampered_coupon_signature_is_rejected_by_external_check(self) -> None:
        world = build_standard_world(self.root / "tampered-coupon")
        desk = world["desk"]
        package = desk.issue_short_coupons(world["case_id"], as_of_beat=5)
        package["coupons"][0]["beat"] = 99
        check = check_coupon_delivery(
            package,
            {
                GATE_A_SIGNER: desk.sealers[GATE_A_SIGNER],
                GATE_B_SIGNER: desk.sealers[GATE_B_SIGNER],
            },
        )
        self.assertFalse(check["valid"])
        self.assertFalse(check["coupons"][0]["signature_valid"])

    def test_demo_module_and_cli_run_end_to_end(self) -> None:
        workspace = Path(__file__).resolve().parents[1]
        demo_root = self.root / "cli-demo"
        proc = subprocess.run(
            [sys.executable, "-m", "duty_tape.dispute_demo", "--root", str(demo_root)],
            cwd=workspace,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        summary = json.loads((demo_root / "demo-summary.json").read_text(encoding="utf-8"))
        self.assertTrue(all(summary["checks"].values()), summary["checks"])

        cli_root = self.root / "duty-cli-demo"
        cli_proc = subprocess.run(
            [str(workspace / "duty-tape"), "dispute-demo", "--root", str(cli_root)],
            cwd=workspace,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cli_proc.returncode, 0, cli_proc.stderr + cli_proc.stdout)
        self.assertTrue((cli_root / "demo-summary.json").exists())


if __name__ == "__main__":
    unittest.main()

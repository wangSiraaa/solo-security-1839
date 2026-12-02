"""Runnable synthetic demonstration for the confidential dispute intake.

Run:

    python3 -m duty_tape.dispute_demo
    python3 demo_dispute.py --root /tmp/dispute-demo

The demo uses only synthetic records and the public test HMAC signers.  It
persists the appeal desk under the chosen root, closes/reopens a second desk
object to prove disk durability, and checks every required block condition.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any

from .dispute import (
    DisputeDesk,
    check_coupon_delivery,
    check_witness_letter,
    find_leaked_values,
    sign_signed_record,
)
from .dispute_scenario import (
    CASE_ID,
    DATE,
    EMPLOYEE_ID,
    FIELD_MAP_SIGNER,
    FIXED_NOW,
    GATE_A_SIGNER,
    GATE_B_SIGNER,
    MISSING_CASE_ID,
    OLD_GRAPH_ID,
    OTHER_REQUESTER_ID,
    PRIVACY_CASE_ID,
    REQUESTER_ID,
    RESTORED_GRAPH_ID,
    WITNESS_ID,
    build_standard_world,
    restored_nonmutex_graph,
)

DEFAULT_ROOT = Path(__file__).resolve().parents[1] / "dispute-demo-state"


def emit(title: str) -> None:
    print("\n" + "=" * 86)
    print(title)
    print("=" * 86)


def show_json(obj: Any, *, limit: int | None = None) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)
    if limit is not None and len(text) > limit:
        text = text[:limit] + "\n... [truncated]"
    print(text)


def compact_conflict(assessment: dict[str, Any]) -> dict[str, Any]:
    conflict = assessment["conflicts"][0]
    return {
        "case_id": assessment["case_id"],
        "status": assessment["status"],
        "graph_id": assessment["graph_id"],
        "internal_overlap_half_open_beats": conflict["overlap_window"],
        "authorized_windows": conflict["authorized_windows"],
        "notice_beat": conflict["authorized_beats"],
        "application_local_alias": conflict["person_alias"],
        "physical_lockers": [
            {
                "side": side["side"],
                "catalog_locker_id": side["locker_id"],
                "physical_locker_id": side["physical_locker_id"],
                "locker_number": side["locker_number"],
                "receipt_ids": side["receipt_ids"],
                "merged_windows": side["merged_windows"],
            }
            for side in conflict["lockers"]
        ],
        "mutex_basis": conflict["mutex_basis"]["mutex_pair"],
    }


def leak_scan(receipt: dict[str, Any]) -> list[str]:
    return find_leaked_values(
        receipt,
        [
            EMPLOYEE_ID,
            f"{DATE}T01:00:00+00:00",
            f"{DATE}T03:00:00+00:00",
            f"{DATE}T04:00:00+00:00",
            f"{DATE}T05:00:00+00:00",
            "PHYS-YI-B1",
        ],
    )


def run_demo(root: str | Path | None = None) -> dict[str, Any]:
    demo_root = Path(root or DEFAULT_ROOT)
    if demo_root.exists():
        shutil.rmtree(demo_root)
    demo_root.mkdir(parents=True, exist_ok=True)
    print(f"合成争议演示状态目录: {demo_root}")
    print("所有员号、馆号、柜图和回条均为合成测试记录；签名使用公开测试密钥。")

    summary: dict[str, Any] = {"root": str(demo_root), "checks": {}}

    # ------------------------------------------------------- 1. normal case
    emit("1. 合成旧班争议：甲柜第1-4拍、乙柜第3-5拍；申诉方仅获第三拍")
    world = build_standard_world(demo_root / "main-case", deadline_beat=20)
    desk = world["desk"]
    assessment = desk.evaluate_case(CASE_ID, method="witness", as_of_beat=5)
    assert assessment["status"] == "ready", assessment
    conflict_view = compact_conflict(assessment)
    show_json(conflict_view)
    evidence = desk.evidence_for_case(CASE_ID, assessment["conflicts"][0]["conflict_id"])
    print("值班席可逐份查验的支撑回条:", evidence["supporting_receipt_ids"])
    summary["checks"]["normal_conflict_authorized_beat_3"] = (
        conflict_view["internal_overlap_half_open_beats"] == [3, 5]
        and conflict_view["authorized_windows"] == [[3, 4]]
        and conflict_view["notice_beat"] == [3]
    )

    emit("2. 所选第一法：共认可见证岗签发最少字段新签函并实际寄出")
    letter = desk.issue_witness_letter(CASE_ID, witness_id=WITNESS_ID, as_of_beat=5)
    external_letter_check = check_witness_letter(
        letter,
        {WITNESS_ID: desk.sealers[WITNESS_ID]},
        world["graph"],
    )
    assert external_letter_check["valid"], external_letter_check
    witness_send = desk.dispatch_case(
        CASE_ID,
        method="witness",
        recipient_id="HALL-YI-B",
        as_of_beat=5,
    )
    assert witness_send["sent"], witness_send
    print("外馆/收方用送达签函和实地柜图独立核验:", json.dumps(external_letter_check, ensure_ascii=False, sort_keys=True))
    print("重岗通知已写出:", witness_send["path"])
    print("通知关键字段:")
    show_json(
        {
            "notice_id": witness_send["notice_id"],
            "method": witness_send["method"],
            "recipient_id": witness_send["recipient_id"],
            "date": witness_send["notice"]["date"],
            "window": witness_send["notice"]["window"],
            "beat": witness_send["notice"]["beat"],
            "person_alias": witness_send["notice"]["person_alias"],
            "lockers": witness_send["notice"]["lockers"],
            "letter_id": letter["letter_id"],
        }
    )
    letter_raw = json.dumps(witness_send["notice"], ensure_ascii=False)
    assert EMPLOYEE_ID not in letter_raw
    assert f"{DATE}T01:00" not in letter_raw and f"{DATE}T05:00" not in letter_raw
    summary["checks"]["witness_letter_sent_only_beat3"] = True

    # --------------------------------------------- 3a. witness temporarily absent
    emit("3a. 条件探针：见证岗临时缺席，该拍必须候办且不寄出新通知")
    desk.set_witness_availability(WITNESS_ID, DATE, 3, 3, False)
    try:
        desk.issue_witness_letter(CASE_ID, witness_id=WITNESS_ID, as_of_beat=5)
        raise AssertionError("witness absence should block a new letter")
    except Exception as exc:  # AttestationNotReady expected
        print("签发被阻止:", type(exc).__name__, getattr(exc, "reason_code", str(exc)))
    witness_absent_send = desk.dispatch_case(
        CASE_ID,
        method="witness",
        recipient_id="HALL-YI-B",
        as_of_beat=5,
    )
    assert not witness_absent_send["sent"]
    assert witness_absent_send["reason_code"] == "witness_absent"
    show_json(witness_absent_send["rejection_receipt"])
    assert leak_scan(witness_absent_send["rejection_receipt"]) == []
    summary["checks"]["witness_absence_holds"] = True

    # --------------------------------------------- 3b. paired short coupons
    emit("3b. 第二法探针：老式门房 initially 未作短联 -> 先补签两张配套短联")
    coupon_missing = desk.dispatch_case(
        CASE_ID,
        method="coupons",
        recipient_id=REQUESTER_ID,
        as_of_beat=5,
    )
    assert not coupon_missing["sent"]
    assert coupon_missing["reason_code"] == "coupon_package_missing"
    print("未作短联时拒寄:", coupon_missing["reason_code"])
    show_json(coupon_missing["rejection_receipt"])

    package = desk.issue_short_coupons(CASE_ID, as_of_beat=5)
    coupon_check = check_coupon_delivery(
        package,
        {
            GATE_A_SIGNER: desk.sealers[GATE_A_SIGNER],
            GATE_B_SIGNER: desk.sealers[GATE_B_SIGNER],
        },
        world["graph"],
    )
    assert coupon_check["valid"], coupon_check
    export = desk.export_attestation(
        CASE_ID,
        "coupons",
        demo_root / "external-hall" / "delivered-two-short-coupons.json",
    )
    print("两张配套短联已投递并由申诉方逐张验签:")
    show_json(coupon_check)
    print("导出包:", export["path"])

    # Coupon path does not depend on the central witness desk.  Keep W1 absent.
    coupon_send = desk.dispatch_case(
        CASE_ID,
        method="coupons",
        recipient_id=REQUESTER_ID,
        as_of_beat=5,
    )
    assert coupon_send["sent"], coupon_send
    assert len(coupon_send["notice"]["attestation"]["coupons"]) == 2
    coupon_raw = json.dumps(coupon_send["notice"], ensure_ascii=False)
    assert EMPLOYEE_ID not in coupon_raw
    assert '"start_beat": 1' not in coupon_raw and '"end_beat": 6' not in coupon_raw
    print("中心见证席仍缺岗，但两张门房短联验签通过，coupon 通知已实际寄出:", coupon_send["path"])
    summary["checks"]["coupons_pre_signed_and_sent_without_witness"] = True

    # ------------------------------------------------------- 4. reopen from disk
    emit("4. 重新打开旧班争议（新进程对象从磁盘恢复）并换入真实恢复柜图")
    reopened = DisputeDesk(world["desk_root"], clock=lambda: FIXED_NOW)
    chain = reopened.verify_ledger()
    assert chain["valid"]
    print("重开后哈希账本校验:", chain)
    restored = restored_nonmutex_graph()
    sign_signed_record(restored, reopened.sealers[FIELD_MAP_SIGNER])
    reopened.ingest_graph(restored)
    reopened.reopen_case(
        CASE_ID,
        reason="用真实恢复柜表重开旧班争议：原乙柜编号对应实柜已换成不互斥第三柜",
        graph_id=RESTORED_GRAPH_ID,
        as_of_beat=9,
    )
    restored_assessment = reopened.evaluate_case(CASE_ID, method="witness", as_of_beat=9)
    show_json(
        {
            "status": restored_assessment["status"],
            "reason_codes": restored_assessment["reason_codes"],
            "conflicts": len(restored_assessment["conflicts"]),
            "active_graph": restored_assessment["graph_id"],
        }
    )
    assert restored_assessment["status"] == "mutex_not_established"
    restored_blocked = reopened.dispatch_case(CASE_ID, method="witness", as_of_beat=9)
    assert not restored_blocked["sent"]
    assert restored_blocked["rejection_receipt"]["reason_code"] == "mutex_not_established"
    show_json(restored_blocked["rejection_receipt"])
    summary["checks"]["restored_nonmutex_graph_no_send"] = True

    emit("5. 柜图回取先前一版，但单独撤销申诉方乙柜查看权：不得按旧许可寄出")
    reopened.reopen_case(
        CASE_ID,
        reason="柜图取先前一版；同时单撤申诉方的乙柜查看权",
        graph_id=OLD_GRAPH_ID,
        as_of_beat=10,
    )
    revoked = reopened.revoke_access_grant(world["grant_b_id"], reason="演示：单撤乙柜查看权")
    print("已撤销授权:", revoked["grant_id"])
    revoked_blocked = reopened.dispatch_case(CASE_ID, method="witness", as_of_beat=10)
    assert not revoked_blocked["sent"]
    assert revoked_blocked["reason_code"] == "not_authorized"
    show_json(revoked_blocked["rejection_receipt"])
    assert leak_scan(revoked_blocked["rejection_receipt"]) == []
    summary["checks"]["revoked_b_grant_blocks_stale_permission"] = True

    outbox_files = sorted((world["desk_root"] / "outbox").rglob("*.json"))
    print("当前 outbox 实际寄出文件数（旧有效通知保留，阻断不写件）:", len(outbox_files))
    for path in outbox_files:
        print(" -", path)
    summary["checks"]["outbox_count_after_reopen_blocks"] = len(outbox_files)

    # ------------------------------------------------------- 6. other edge cases
    emit("6a. 班册有安排但无真实到岗回条：只能发资料待补")
    missing_world = build_standard_world(
        demo_root / "missing-materials",
        case_id=MISSING_CASE_ID,
        include_receipts=("A",),
    )
    missing_assessment = missing_world["desk"].evaluate_case(MISSING_CASE_ID, as_of_beat=5)
    missing_result = missing_world["desk"].dispatch_case(MISSING_CASE_ID, as_of_beat=5)
    print("评估状态:", missing_assessment["status"])
    show_json(missing_result["rejection_receipt"])
    assert missing_result["reason_code"] == "materials_required"
    assert list((missing_world["desk_root"] / "outbox").rglob("*.json")) == []
    summary["checks"]["missing_receipt_materials_only"] = True

    emit("6b. 未获准的另一请求方：拒件回条不得携带未披露时间/员号/实柜")
    privacy_world = build_standard_world(
        demo_root / "unauthorized-party",
        case_id=PRIVACY_CASE_ID,
        requester_id=OTHER_REQUESTER_ID,
        grant_sides=(),
    )
    privacy_assessment = privacy_world["desk"].evaluate_case(PRIVACY_CASE_ID, as_of_beat=5)
    privacy_result = privacy_world["desk"].dispatch_case(PRIVACY_CASE_ID, as_of_beat=5)
    print("值班席内部仍可见完整重叠:", privacy_assessment["conflicts"][0]["overlap_window"])
    show_json(privacy_result["rejection_receipt"])
    leaks = leak_scan(privacy_result["rejection_receipt"])
    assert leaks == [], leaks
    assert privacy_result["reason_code"] == "not_authorized"
    summary["checks"]["unauthorized_rejection_no_time_leak"] = True

    final_chain = reopened.verify_ledger()
    assert final_chain["valid"]
    summary["checks"]["hash_ledger_valid_after_reopen"] = True
    summary["outbox_files"] = [str(p) for p in outbox_files]
    summary["final_ledger"] = final_chain
    summary_path = demo_root / "demo-summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    emit("演示结论")
    print(
        "外馆可拿的最小证明有两种：(1) 共认可见证岗新签的最少字段冲突函，"
        "只含授权第三拍、两个实柜定位、申请内别名和可查依据；"
        "(2) 两侧门房在真实回条上配套签出、裁剪到授权区间的两张短联，"
        "由申诉方逐张验签。换柜后不互斥、授权被撤、见证缺席、短联未签或缺回条时，"
        "程序均不实际寄出，且拒件不泄露未授权时间。"
    )
    print("汇总文件:", summary_path)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run synthetic dispute reopen demonstration")
    parser.add_argument("--root", default=None, help="state/output root (default: ./dispute-demo-state)")
    args = parser.parse_args(argv)
    summary = run_demo(args.root)
    print("\nCHECKS")
    for name, ok in summary["checks"].items():
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    return 0 if all(bool(v) for v in summary["checks"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import copy
import unittest
from pathlib import Path

from museum_update import audit, controller
from museum_update.errors import StateError
from museum_update.security import sign_payload
from museum_update.store import Store
from tests.test_controller import PACKAGE

ROOT = Path(__file__).resolve().parent.parent


class AuditTestBase(unittest.TestCase):
    """搭出题目示例夜班：甲/乙实际办阅，丙只写槽试机，丁为同型号备机。"""

    def setUp(self) -> None:
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state")
        self.state = controller.initialize_state(self.store, force=True, package_dir=PACKAGE)
        self.shift = 1
        controller.advance_shift(self.store, self.state, 1)
        for mid, area in (("M1", "ROOM-A"), ("M2", "ROOM-B"), ("M3", "ROOM-A")):
            controller.assign_machine_area(self.store, self.state, mid, area)
        # 开馆/闭馆签名当班记录：甲乙丙齐全。
        for mid in ("M1", "M2", "M3"):
            controller.register_shift_gate(self.store, self.state, mid, phase="open", by="lib-chen")
        # 甲办 1 次、乙办 2 次（两台都入册；乙的两次只占一个编号）。
        controller.field_operation(
            self.store, self.state, "M1", "read-archive-card CARD-1001", operator="staff-lin"
        )
        controller.field_operation(
            self.store, self.state, "M2", "read-archive-card CARD-1002", operator="staff-lin"
        )
        controller.field_operation(
            self.store, self.state, "M2", "read-archive-card CARD-1003", operator="staff-zhao"
        )
        # 丙：装包+写槽+试启通过，但不办任何现场业务。
        order = {
            "order_id": "TICKET-M3",
            "package_order_id": "ORD-G6-001",
            "machine": "M3",
            "package": str(PACKAGE),
            "target_slot": "b",
        }
        controller.install_order(self.store, self.state, order)
        controller.boot_machine(self.store, self.state, "M3", "pass", note="丙只试机不办阅")
        # 丁：同型号备机；即便办了操作也无替检资格。
        controller.register_standby_machine(self.store, self.state, "M4", label="丁机", serial="DING-0004")
        for mid in ("M1", "M2", "M3"):
            controller.register_shift_gate(self.store, self.state, mid, phase="close", by="lib-chen")
        self.state = self.store.load()

        self.room_secrets = {"ROOM-A": "secret-a", "ROOM-B": "secret-b"}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def signed_area(self, area: str, machines, count: int) -> dict:
        payload = {
            "area": area,
            "requires_machines": list(machines),
            "required_distinct_count": count,
        }
        payload["signature_secret"] = self.room_secrets[area]
        payload["signature"] = sign_payload(self.room_secrets[area], payload)
        return payload

    def evidence(self, permutation, areas=None, packets=None, *, include_secrets=True):
        from museum_update.evidence import build_evidence

        return build_evidence(
            self.state,
            self.shift,
            permutation,
            areas or [],
            review_packets=packets,
            include_secrets=include_secrets,
        )

    def packet(self, machine: str) -> dict:
        from museum_update.evidence import build_review_packet

        return build_review_packet(self.state, machine, self.shift)


class DutyRosterTests(AuditTestBase):
    def test_only_machines_with_accepted_reads_are_rostered(self):
        anomalies: list[audit.Anomaly] = []
        roster = audit.build_duty_roster(
            self.evidence(["M1", "M2", "M3", "M4"]), self.shift, anomalies=anomalies
        )
        by_machine = {entry.machine: entry for entry in roster}
        self.assertTrue(by_machine["M1"].eligible)
        self.assertTrue(by_machine["M2"].eligible)
        # 丙装包试启通过却没办业务：不属当班名册。
        self.assertFalse(by_machine["M3"].eligible)
        self.assertIn("no_accepted_read_service_this_shift", by_machine["M3"].exclusions)
        # 丁是备机：无替检资格。
        self.assertFalse(by_machine["M4"].eligible)
        self.assertIn("standby_machine_has_no_substitution_eligibility", by_machine["M4"].exclusions)

    def test_ten_reads_still_one_roster_number(self):
        for _ in range(8):  # 乙已有 2 次，凑到 10 次
            controller.field_operation(
                self.store, self.state, "M2", "read-archive-card CARD-X", operator="staff-lin"
            )
        self.state = self.store.load()
        roster = audit.build_duty_roster(self.evidence(["M2"]), self.shift)
        m2 = next(entry for entry in roster if entry.machine == "M2")
        self.assertEqual(m2.read_count, 10)
        self.assertTrue(m2.eligible)  # 仍只占一个编号
        self.assertEqual(audit.draw_machine_ids(roster, ["M2", "M2", "M2"], 1), ["M2"])

    def test_missing_gate_signature_keeps_machine_off_roster(self):
        self.state["machines"]["M1"]["shift_gates"] = [
            g for g in self.state["machines"]["M1"]["shift_gates"] if g["phase"] != "close"
        ]
        roster = audit.build_duty_roster(self.evidence(["M1"]), self.shift)
        m1 = next(entry for entry in roster if entry.machine == "M1")
        self.assertFalse(m1.eligible)
        self.assertFalse(m1.gates_ok)
        self.assertIn("signed_gate_records_incomplete", m1.exclusions)

    def test_tampered_gate_signature_detected(self):
        gate = self.state["machines"]["M1"]["shift_gates"][0]
        gate["by"] = "forged"  # 改内容不重签
        roster = audit.build_duty_roster(self.evidence(["M1"]), self.shift)
        m1 = next(entry for entry in roster if entry.machine == "M1")
        self.assertFalse(m1.gates_ok)


class DrawTests(AuditTestBase):
    PERMUTATION = ["M4", "M3", "M1", "M2"]

    def test_skips_non_batch_ids_and_takes_contract_count(self):
        roster = audit.build_duty_roster(self.evidence(self.PERMUTATION), self.shift)
        drawn = audit.draw_machine_ids(roster, self.PERMUTATION, 2)
        # 丁（备机/非本批）、丙（无查阅）跳过，顺次取甲、乙。
        self.assertEqual(drawn, ["M1", "M2"])

    def test_shortfall_is_recorded_not_backfilled(self):
        anomalies: list[audit.Anomaly] = []
        roster = audit.build_duty_roster(
            self.evidence(self.PERMUTATION), self.shift, anomalies=anomalies
        )
        drawn = audit.draw_machine_ids(roster, self.PERMUTATION, 3, anomalies=anomalies)
        # 名册只有甲乙两台，第三台不得用丙/丁补足。
        self.assertEqual(drawn, ["M1", "M2"])
        self.assertTrue(any(a.code == "draw_shortfall" for a in anomalies))

    def test_standby_even_with_reads_cannot_be_drawn(self):
        # 给备机丁也登记一条查阅，仍必须被跳过。
        self.state["machines"]["M4"]["field_operations"].append(
            {
                "shift": self.shift,
                "at": "2026-01-01T00:00:00+00:00",
                "operator": "staff-lin",
                "operation": "read-archive-card CARD-9",
                "generation": 5,
                "contract": "field-ops-v5",
                "service": "read-archive-card",
                "accepted": True,
            }
        )
        roster = audit.build_duty_roster(self.evidence(["M4", "M1"]), self.shift)
        self.assertEqual(audit.draw_machine_ids(roster, ["M4", "M1"], 1), ["M1"])

    def test_standby_with_complete_signed_gates_is_still_excluded(self):
        # 备机把开/闭馆记录补齐也不能取得替检资格：排除原因只剩 standby。
        from museum_update.security import sign_payload

        m4 = self.state["machines"]["M4"]
        for phase in ("open", "close"):
            payload = {
                "schema": audit.GATE_SCHEMA,
                "gate_id": f"G-M4-{phase}",
                "machine": "M4",
                "device_serial": m4["serial"],
                "shift": self.shift,
                "phase": phase,
                "by": "lib-chen",
                "note": "",
            }
            payload["signature"] = sign_payload(m4["device_secret"], payload)
            m4["shift_gates"].append(payload)
        roster = audit.build_duty_roster(self.evidence(["M4"]), self.shift)
        m4_entry = next(entry for entry in roster if entry.machine == "M4")
        self.assertTrue(m4_entry.gates_ok)
        self.assertFalse(m4_entry.eligible)
        # 签名当班记录齐全，但备机身份与零查阅仍把它挡在名册外。
        self.assertEqual(
            set(m4_entry.exclusions),
            {"standby_machine_has_no_substitution_eligibility", "no_accepted_read_service_this_shift"},
        )

    def test_non_read_field_operation_does_not_count_as_duty(self):
        # 设备维护类现场操作不是受控查阅，不能据此入册。
        controller.field_operation(
            self.store, self.state, "M3", "peripheral-calibration", operator="tech-wu"
        )
        self.state = self.store.load()
        roster = audit.build_duty_roster(self.evidence(["M3"]), self.shift)
        m3 = next(entry for entry in roster if entry.machine == "M3")
        self.assertEqual(m3.read_count, 0)
        self.assertFalse(m3.eligible)


class ReviewPacketTests(AuditTestBase):
    def test_complete_packets_verify_and_areas_settle(self):
        areas = [
            self.signed_area("ROOM-A", ["M3", "M1"], 1),
            self.signed_area("ROOM-B", ["M2"], 1),
        ]
        packets = {"M1": self.packet("M1"), "M2": self.packet("M2")}
        report = audit.run_lottery_audit(
            self.evidence(["M4", "M3", "M1", "M2"], areas, packets), self.shift, 2
        )
        self.assertEqual(report["drawn_machines"], ["M1", "M2"])
        self.assertEqual(report["verified_machines"], ["M1", "M2"])
        self.assertTrue(all(area["met"] for area in report["areas"]))
        self.assertTrue(report["all_area_statements_releasable"])
        # 外发声明不含任何读者/书目字段。
        for area in report["areas"]:
            statement = area["statement"]
            self.assertNotIn("operator", statement)
            self.assertNotIn("operation", statement)
            self.assertEqual(statement["status"], "releasable")

    def test_missing_packet_is_not_submitted_and_not_backfilled(self):
        areas = [self.signed_area("ROOM-A", ["M3", "M1"], 1)]
        packets = {"M2": self.packet("M2")}  # 甲的材料故意不交
        report = audit.run_lottery_audit(
            self.evidence(["M4", "M3", "M1", "M2"], areas, packets), self.shift, 2
        )
        self.assertEqual(report["not_submitted_machines"], ["M1"])
        self.assertEqual(report["drawn_machines"], ["M1", "M2"])  # 抽签结果不改变
        room_a = next(a for a in report["areas"] if a["area"] == "ROOM-A")
        self.assertFalse(room_a["met"])
        self.assertEqual(room_a["statement"]["status"], "pending_verification")
        self.assertTrue(any(a["code"] == "evidence_not_submitted" for a in report["anomalies"]))

    def test_packet_for_undrawn_machine_is_rejected(self):
        # 丙未被抽中，复检员若替它交包必须不予采纳。
        packets = {"M1": self.packet("M1"), "M2": self.packet("M2"), "M3": self.packet("M3")}
        report = audit.run_lottery_audit(
            self.evidence(["M4", "M3", "M1", "M2"], [], packets), self.shift, 2
        )
        self.assertTrue(any(a["code"] == "packet_for_undrawn_machine" for a in report["anomalies"]))
        self.assertNotIn("M3", report["verified_machines"])

    def test_packet_leaking_borrower_or_bibliography_is_rejected(self):
        packet = self.packet("M1")
        packet["operator"] = "staff-lin"  # 借阅办理人不得随外发材料带出
        report = audit.run_lottery_audit(
            self.evidence(["M1", "M2"], [], {"M1": packet, "M2": self.packet("M2")}), self.shift, 2
        )
        m1 = next(p for p in report["review_packets"] if p["machine"] == "M1")
        self.assertEqual(m1["status"], "invalid")
        self.assertTrue(any(a["code"] == "packet_leaks_sensitive_data" for a in report["anomalies"]))

    def test_flow_tampering_is_detected(self):
        packet = self.packet("M2")
        packet["read_count"] = 99  # 与夜班流水不符
        report = audit.run_lottery_audit(
            self.evidence(["M1", "M2"], [], {"M1": self.packet("M1"), "M2": packet}), self.shift, 2
        )
        m2 = next(p for p in report["review_packets"] if p["machine"] == "M2")
        self.assertEqual(m2["status"], "invalid")
        failed = {c["name"] for c in m2["checks"] if c["result"] == "fail"}
        self.assertIn("read_count_matches_distinct_journal", failed)

    def test_wrong_slot_digest_is_detected(self):
        packet = self.packet("M1")
        packet["package_set_digest"] = "sha256:" + "0" * 64
        report = audit.run_lottery_audit(
            self.evidence(["M1", "M2"], [], {"M1": packet, "M2": self.packet("M2")}), self.shift, 2
        )
        m1 = next(p for p in report["review_packets"] if p["machine"] == "M1")
        failed = {c["name"] for c in m1["checks"] if c["result"] == "fail"}
        self.assertIn("package_set_digest_matches_slot", failed)


class AreaTests(AuditTestBase):
    def test_unsigned_area_list_blocks_release(self):
        area = {
            "area": "ROOM-A",
            "requires_machines": ["M1"],
            "required_distinct_count": 1,
            "signature_secret": "secret-a",
            "signature": "deadbeef",  # 错误签名
        }
        packets = {"M1": self.packet("M1"), "M2": self.packet("M2")}
        report = audit.run_lottery_audit(
            self.evidence(["M1", "M2"], [area], packets), self.shift, 2
        )
        room_a = next(a for a in report["areas"] if a["area"] == "ROOM-A")
        self.assertFalse(room_a["signed_list"])
        self.assertFalse(room_a["met"])
        self.assertEqual(room_a["statement"]["status"], "pending_verification")

    def test_distinct_machine_count_uses_dedup(self):
        # 同区要求两台不同机器，但只有甲一台核实通过 → 不达标。
        areas = [self.signed_area("ROOM-A", ["M1", "M3"], 2)]
        packets = {"M1": self.packet("M1"), "M2": self.packet("M2")}
        report = audit.run_lottery_audit(
            self.evidence(["M4", "M3", "M1", "M2"], areas, packets), self.shift, 2
        )
        room_a = report["areas"][0]
        self.assertEqual(room_a["verified_machines"], ["M1"])
        self.assertFalse(room_a["met"])


class ReplayTests(AuditTestBase):
    def test_same_evidence_replays_to_identical_report(self):
        areas = [self.signed_area("ROOM-A", ["M3", "M1"], 1)]
        packets = {"M1": self.packet("M1"), "M2": self.packet("M2")}
        evidence = self.evidence(["M4", "M3", "M1", "M2"], areas, packets)
        first = audit.run_lottery_audit(copy.deepcopy(evidence), self.shift, 2)
        second = audit.run_lottery_audit(copy.deepcopy(evidence), self.shift, 2)
        self.assertEqual(first, second)

    def test_alternate_jurisdiction_and_order_can_be_rechecked(self):
        # 审查人带另一套辖区约定与抽签次序复核：同一份夜班流水，结论随输入确定。
        alt_areas = [self.signed_area("ROOM-B", ["M2"], 1)]
        alt_permutation = ["M2", "M1", "M3", "M4"]
        packets = {"M2": self.packet("M2"), "M1": self.packet("M1")}
        report = audit.run_lottery_audit(
            self.evidence(alt_permutation, alt_areas, packets), self.shift, 1
        )
        self.assertEqual(report["drawn_machines"], ["M2"])
        self.assertTrue(report["areas"][0]["met"])

    def test_evidence_without_secrets_fails_closed(self):
        evidence = self.evidence(["M1"], include_secrets=False)
        report = audit.run_lottery_audit(evidence, self.shift, 1)
        # 没有信任渠道拿到设备密钥时，签名类核对一律不通过，机器不能被核实。
        self.assertEqual(report["verified_machines"], [])
        self.assertTrue(
            any("设备密钥" in a["detail"] for a in report["anomalies"])
        )


class InputValidationTests(AuditTestBase):
    def test_bad_schema_rejected(self):
        evidence = self.evidence(["M1"])
        evidence["schema"] = "other"
        with self.assertRaises(StateError):
            audit.run_lottery_audit(evidence, self.shift, 1)

    def test_required_count_must_be_positive(self):
        roster = audit.build_duty_roster(self.evidence(["M1"]), self.shift)
        with self.assertRaises(StateError):
            audit.draw_machine_ids(roster, ["M1"], 0)


class ShiftScopingTests(AuditTestBase):
    def test_roster_is_scoped_to_audited_shift(self):
        # 甲在第 1 班办过阅；推进到第 2 班，甲不再办业务也不补开关馆记录。
        controller.advance_shift(self.store, self.state, 1)
        self.state = self.store.load()
        roster_shift2 = audit.build_duty_roster(self.evidence(["M1"]), 2)
        m1_shift2 = next(entry for entry in roster_shift2 if entry.machine == "M1")
        self.assertEqual(m1_shift2.read_count, 0)
        self.assertFalse(m1_shift2.eligible)
        # 同一份证据关账第 1 班，甲仍然入册。
        roster_shift1 = audit.build_duty_roster(self.evidence(["M1"]), 1)
        self.assertTrue(next(e for e in roster_shift1 if e.machine == "M1").eligible)

    def test_rejected_operation_does_not_count(self):
        # 停用机上的操作会被控制器拒绝；即便流水里出现 accepted=False 也不计入。
        self.state["machines"]["M3"]["field_operations"].append(
            {
                "shift": self.shift,
                "at": "2026-01-01T00:00:00+00:00",
                "operator": "staff-lin",
                "operation": "read-archive-card CARD-X",
                "generation": 6,
                "contract": "field-ops-v6",
                "service": "read-archive-card",
                "accepted": False,
            }
        )
        roster = audit.build_duty_roster(self.evidence(["M3"]), self.shift)
        m3 = next(entry for entry in roster if entry.machine == "M3")
        self.assertEqual(m3.read_count, 0)
        self.assertFalse(m3.eligible)


if __name__ == "__main__":
    unittest.main()

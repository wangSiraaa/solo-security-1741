"""夜间受控查阅抽签复检引擎（纯函数，无持久化、无副作用）。

流程严格对应委托合同：

1. 关账名册：只收本批当班、且当晚实际办理过受控查阅（read-archive-card）
   的机器；装过包/写过槽/试启通过但没办业务的机器、备机一律不收。
   一台一晚办十次查阅仍只占一个编号。
2. 抽签：封样人在名册关账后才交来一张完整候选机号排列；按其顺序跳过
   非本批号（不在名册内）的机号，取满合同规定台数。材料未交不递补。
3. 复检：复检员只能为点中的机号提交该次在役分区、装件和阅览流水；
   签名、槽位摘要、流水一致性逐项核对，缺一笔记 not_submitted/invalid。
4. 区域结算：按阅览室签过名的区域清单与每区要求看到的不同机器数结算；
   达标才准公开开班声明，声明里只带机号和计数，不带借阅者/书目。

引擎不碰全局状态、不读文件：同一份 evidence 包在任何机器上重放都得到
同一份报告，审查人可以带着另一套辖区约定、抽签次序和夜班流水复核。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from .errors import StateError
from .security import verify_signature

GATE_SCHEMA = "museum-shift-gate/v1"
EVIDENCE_SCHEMA = "museum-review-evidence/v1"
READ_SERVICE = "read-archive-card"

# 复检材料里允许出现的字段。阅览流水只保留机号/班点/时间/代次/合同，
# 借阅者（operator 之外的个人标识）与书目（operation 全文）在出证时就
# 必须抽离，审计引擎拒绝携带这些字段的外发包。
PACKET_ALLOWED_KEYS = {
    "schema",
    "machine",
    "shift",
    "active_slot",
    "slot_generation",
    "package_set_digest",
    "read_flow",
    "read_count",
}
READ_FLOW_ALLOWED_KEYS = {"shift", "at", "generation", "contract"}
SENSITIVE_KEYS = {"operator", "operation", "borrower", "reader", "book", "bibliography", "card_id"}


@dataclass
class Anomaly:
    code: str
    machine: Optional[str]
    detail: str

    def as_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "machine": self.machine, "detail": self.detail}


@dataclass
class RosterEntry:
    machine: str
    shift: int
    read_count: int
    area: Optional[str]
    gates_ok: bool
    eligible: bool
    exclusions: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "machine": self.machine,
            "shift": self.shift,
            "read_count": self.read_count,
            "area": self.area,
            "signed_gates_complete": self.gates_ok,
            "eligible": self.eligible,
            "exclusions": list(self.exclusions),
        }


def _anomaly(anomalies: List[Anomaly], code: str, machine: Optional[str], detail: str) -> None:
    anomalies.append(Anomaly(code, machine, detail))


def _verify_gate(machine_evidence: Dict[str, Any], gate: Dict[str, Any], phase: str) -> Optional[str]:
    secret = machine_evidence.get("device_secret")
    if not isinstance(secret, str):
        return f"缺少 {phase} 当班记录的设备密钥，验签无法完成（按不通过处理）"
    if gate.get("schema") != GATE_SCHEMA:
        return f"{phase} 当班记录 schema 不是 {GATE_SCHEMA}"
    if gate.get("phase") != phase:
        return f"{phase} 当班记录相位字段不是 {phase}"
    if not verify_signature(secret, gate):
        return f"{phase} 当班记录设备签名无效"
    if gate.get("machine") != machine_evidence.get("id"):
        return f"{phase} 当班记录机器号与该机不一致"
    return None


def _signed_gates_complete(
    machine_evidence: Dict[str, Any], shift: int, anomalies: List[Anomaly], machine_id: str
) -> bool:
    """开馆、闭馆两条当班记录都在、班点一致且签名有效。"""
    gates = machine_evidence.get("shift_gates") or []
    by_phase: Dict[str, Dict[str, Any]] = {}
    for gate in gates:
        if isinstance(gate, dict) and gate.get("shift") == shift and gate.get("phase") in ("open", "close"):
            by_phase[str(gate["phase"])] = gate
    ok = True
    for phase in ("open", "close"):
        gate = by_phase.get(phase)
        if gate is None:
            _anomaly(anomalies, "missing_signed_gate", machine_id, f"缺少第 {shift} 班 {phase} 签过名的当班记录")
            ok = False
            continue
        problem = _verify_gate(machine_evidence, gate, phase)
        if problem:
            _anomaly(anomalies, "bad_signed_gate", machine_id, problem)
            ok = False
    return ok


def _read_records(machine_evidence: Dict[str, Any], shift: int) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for op in machine_evidence.get("field_operations") or []:
        if not isinstance(op, dict) or op.get("shift") != shift:
            continue
        service = op.get("service")
        # 兼容只带 operation 全文的原始流水：以合同动作前缀判定。
        is_read = service == READ_SERVICE or (
            service is None and isinstance(op.get("operation"), str) and op["operation"].startswith(READ_SERVICE)
        )
        if is_read and op.get("accepted", True):
            records.append(op)
    return records


def build_duty_roster(
    evidence: Dict[str, Any],
    shift: int,
    *,
    anomalies: Optional[List[Anomaly]] = None,
) -> List[RosterEntry]:
    """关账：逐台判定当晚是否真正当班并办过受控查阅。

    入册（eligible=True）必须同时满足：
      - role 不是 standby（备机同型号也无替检资格）；
      - 本班有至少一条被接受的 read-archive-card 查阅流水；
      - 开馆/闭馆签名当班记录齐全且验签通过。
    写槽、试启通过、开机回执本身都不构成当班依据。
    """
    anomalies = [] if anomalies is None else anomalies
    entries: List[RosterEntry] = []
    machines = evidence.get("machines")
    if not isinstance(machines, dict):
        raise StateError("evidence.machines 必须是 机器号 -> 机器证据 的对象")
    for machine_id, machine_evidence in machines.items():
        if not isinstance(machine_evidence, dict):
            raise StateError(f"机器 {machine_id} 的证据必须是对象")
        exclusions: List[str] = []
        role = machine_evidence.get("role", "active")
        if role == "standby":
            exclusions.append("standby_machine_has_no_substitution_eligibility")
        reads = _read_records(machine_evidence, shift)
        if not reads:
            exclusions.append("no_accepted_read_service_this_shift")
        gates_ok = _signed_gates_complete(machine_evidence, shift, anomalies, machine_id)
        if not gates_ok:
            exclusions.append("signed_gate_records_incomplete")
        eligible = not exclusions
        if not eligible:
            _anomaly(
                anomalies,
                "roster_exclusion",
                machine_id,
                f"第 {shift} 班不关入名册：{', '.join(exclusions)}",
            )
        entries.append(
            RosterEntry(
                machine=machine_id,
                shift=shift,
                read_count=len(reads),
                area=machine_evidence.get("area"),
                gates_ok=gates_ok,
                eligible=eligible,
                exclusions=exclusions,
            )
        )
    return entries


def draw_machine_ids(
    roster: Sequence[RosterEntry],
    candidate_permutation: Sequence[str],
    required_count: int,
    *,
    anomalies: Optional[List[Anomaly]] = None,
) -> List[str]:
    """按封样人事后交来的完整排列抽签。

    只按排列顺序保留"本批号"（eligible 名册内）机号，取满 required_count。
    排列里的重复机号只生效一次；排列之外、备机、试机机号一律跳过，
    不影响台数，也不允许找下一台补足未交材料。
    """
    anomalies = [] if anomalies is None else anomalies
    if not isinstance(required_count, int) or required_count <= 0:
        raise StateError("合同规定台数必须是正整数")
    if not isinstance(candidate_permutation, list) or not candidate_permutation:
        raise StateError("封样人候选机号排列必须是非空数组")
    eligible_ids = {entry.machine for entry in roster if entry.eligible}
    drawn: List[str] = []
    seen: set[str] = set()
    for candidate in candidate_permutation:
        if not isinstance(candidate, str):
            _anomaly(anomalies, "non_string_candidate", None, f"候选排列含非字符串机号: {candidate!r}，跳过")
            continue
        if candidate in seen:
            continue
        seen.add(candidate)
        if candidate not in eligible_ids:
            # 丁站这类只试机/不在本批名册的机号：跳过，不占编号。
            continue
        drawn.append(candidate)
        if len(drawn) == required_count:
            break
    if len(drawn) < required_count:
        _anomaly(
            anomalies,
            "draw_shortfall",
            None,
            f"名册内仅能抽出 {len(drawn)} 台，合同要求 {required_count} 台；不允许以非名册机补足",
        )
    return drawn


def _redact_flow(op: Dict[str, Any]) -> Dict[str, Any]:
    """从原始现场操作里抽出可外发的阅览流水（去掉借阅者与书目）。"""
    return {
        "shift": op.get("shift"),
        "at": op.get("at"),
        "generation": op.get("generation"),
        "contract": op.get("contract"),
    }


def _validate_packet_shape(packet: Dict[str, Any], anomalies: List[Anomaly], machine_id: str) -> bool:
    leaked = SENSITIVE_KEYS & set(packet)
    if leaked:
        _anomaly(
            anomalies,
            "packet_leaks_sensitive_data",
            machine_id,
            f"外发复检夹带禁止外带字段（借阅者/书目等）: {sorted(leaked)}",
        )
    extra = set(packet) - PACKET_ALLOWED_KEYS
    if extra:
        _anomaly(anomalies, "packet_contains_unallowed_fields", machine_id, f"复检包含多余字段: {sorted(extra)}")
    if leaked or extra:
        return False
    for item in packet.get("read_flow", []):
        if not isinstance(item, dict):
            _anomaly(anomalies, "packet_bad_read_flow", machine_id, "阅览流水条目必须是对象")
            return False
        item_leak = SENSITIVE_KEYS & set(item)
        item_extra = set(item) - READ_FLOW_ALLOWED_KEYS
        if item_leak:
            _anomaly(
                anomalies,
                "packet_read_flow_leak",
                machine_id,
                f"阅览流水夹带禁止外带字段（借阅者/书目等）: {sorted(item_leak)}",
            )
            return False
        if item_extra:
            _anomaly(
                anomalies,
                "packet_read_flow_leak",
                machine_id,
                f"阅览流水含未最小化字段: {sorted(item_extra)}",
            )
            return False
    return True


def _check_packet(
    machine_evidence: Dict[str, Any],
    packet: Optional[Dict[str, Any]],
    shift: int,
    roster_entry: RosterEntry,
    anomalies: List[Anomaly],
) -> Dict[str, Any]:
    machine_id = roster_entry.machine
    if packet is None:
        _anomaly(anomalies, "evidence_not_submitted", machine_id, "点中机号的复检材料未到；照实记未交，不找下一台补足")
        return {
            "machine": machine_id,
            "status": "not_submitted",
            "checks": [],
            "read_flow": [],
            "read_count": 0,
        }
    if not isinstance(packet, dict):
        _anomaly(anomalies, "evidence_bad_shape", machine_id, "复检材料必须是 JSON 对象")
        return {"machine": machine_id, "status": "invalid", "checks": [], "read_flow": [], "read_count": 0}

    checks: List[Dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "result": "pass" if ok else "fail", "detail": detail})
        if not ok:
            _anomaly(anomalies, f"check_failed:{name}", machine_id, detail or name)

    shape_ok = _validate_packet_shape(packet, anomalies, machine_id)
    check("packet_schema_and_minimization", shape_ok)
    check("packet_machine_matches_draw", packet.get("machine") == machine_id, f"包内机号={packet.get('machine')!r}")
    check("packet_shift_matches_audit", packet.get("shift") == shift, f"包内班点={packet.get('shift')!r}")

    expected_slot = machine_evidence.get("active_slot")
    expected_generation = (machine_evidence.get("slots", {}).get(expected_slot, {}) or {}).get("generation")
    expected_digest = (machine_evidence.get("slots", {}).get(expected_slot, {}) or {}).get("set_digest")
    check("active_slot_matches_controller", packet.get("active_slot") == expected_slot,
          f"复检在役分区={packet.get('active_slot')!r}，更新器现役槽={expected_slot!r}")
    check("slot_generation_matches_controller", packet.get("slot_generation") == expected_generation,
          f"复检代次={packet.get('slot_generation')!r}，更新器代次={expected_generation!r}")
    check("package_set_digest_matches_slot", packet.get("package_set_digest") == expected_digest,
          "装件整套摘要必须与在役槽内材料逐文件摘要集一致")

    expected_flow = [_redact_flow(op) for op in _read_records(machine_evidence, shift)]
    actual_flow = packet.get("read_flow") or []
    flow_ok = actual_flow == expected_flow
    check("read_flow_matches_journal", flow_ok, "阅览流水必须与更新器夜班流水逐条一致（且已脱敏）")
    check(
        "read_count_matches_distinct_journal",
        packet.get("read_count") == roster_entry.read_count,
        f"复检计数={packet.get('read_count')!r}，关账计数={roster_entry.read_count}（一台十次仍只占一个编号）",
    )

    # 开机/当班依据：点中机号在该班在役槽的开机/试启回执要能找回并验签。
    # 机器可能在本班开始前已接班（例如第 0 班试启通过、第 1 班直接办阅），
    # 因此依据是"覆盖现役槽、班点不晚于受审班"的最近回执，而不是本班必须
    # 再开一次机；失败/被阻止的回执不能充当在役依据。出厂即完好、从未产生
    # 回执的在役槽（last_result=pass）以槽位材料本身为开机依据。
    gates_ok = _signed_gates_complete(machine_evidence, shift, anomalies, machine_id)
    check("signed_open_close_gates_present", gates_ok)
    secret = machine_evidence.get("device_secret")
    secret_available = isinstance(secret, str)
    active_receipts = [
        r
        for r in machine_evidence.get("receipts", [])
        if isinstance(r, dict)
        and r.get("slot") == expected_slot
        and isinstance(r.get("shift"), int)
        and r["shift"] <= shift
        and r.get("result") == "pass"
    ]
    shift_receipts = [
        r
        for r in machine_evidence.get("receipts", [])
        if isinstance(r, dict) and r.get("shift") == shift
    ]
    shift_sigs_ok = secret_available and all(verify_signature(secret, r) for r in shift_receipts)
    slot_self_check_ok = expected_digest is not None and (
        machine_evidence.get("slots", {}).get(expected_slot, {}) or {}
    ).get("last_result") == "pass"
    active_sigs_ok = not active_receipts or (
        secret_available and all(verify_signature(secret, r) for r in active_receipts)
    )
    boot_ok = secret_available and slot_self_check_ok and shift_sigs_ok and active_sigs_ok
    check(
        "active_slot_boot_basis_signed",
        boot_ok,
        "在役槽须有合格开机依据（签名回执或出厂完好槽位自检），且本班回执签名均可验",
    )

    status = "verified" if all(c["result"] == "pass" for c in checks) else "invalid"
    return {
        "machine": machine_id,
        "status": status,
        "checks": checks,
        "read_flow": actual_flow,
        "read_count": packet.get("read_count"),
    }


def _settle_areas(
    evidence: Dict[str, Any],
    drawn: Sequence[str],
    packet_results: Dict[str, Dict[str, Any]],
    roster_by_machine: Dict[str, RosterEntry],
    anomalies: List[Anomaly],
) -> List[Dict[str, Any]]:
    area_lists = evidence.get("area_lists")
    if not isinstance(area_lists, list):
        raise StateError("evidence.area_lists 必须是阅览室区域清单数组")
    results: List[Dict[str, Any]] = []
    for area in area_lists:
        area_id = area.get("area")
        required_machines = area.get("requires_machines")
        if not isinstance(area_id, str) or not isinstance(required_machines, list):
            raise StateError("每个区域清单必须包含 area 字符串与 requires_machines 数组")
        secret = area.get("signature_secret")
        signature = area.get("signature")
        signed = isinstance(secret, str) and isinstance(signature, str) and verify_signature(secret, area)
        if not signed:
            _anomaly(anomalies, "area_list_signature_invalid", area_id, "阅览室区域清单签名无效，不能据此交付")
        # 该区要求看到的、且确实在抽签结果里、且材料核实通过的不同机号。
        present = sorted(
            {
                mid
                for mid in required_machines
                if mid in drawn and packet_results.get(mid, {}).get("status") == "verified"
                and roster_by_machine.get(mid, RosterEntry(mid, 0, 0, None, False, False)).area == area_id
            }
        )
        demand = int(area.get("required_distinct_count", len(required_machines)))
        met = signed and len(present) >= demand
        if not met and signed:
            _anomaly(
                anomalies,
                "area_demand_unmet",
                area_id,
                f"要求看到 {demand} 台不同机器，实际核实通过 {len(present)} 台：{present}；声明保持待核",
            )
        # 准公开声明：只有机号与计数，绝不带 operator/operation/书目/借阅者。
        statement = {
            "area": area_id,
            "status": "releasable" if met else "pending_verification",
            "required_distinct_count": demand,
            "verified_machines": present,
            "note": "开班声明仅含机号与台数；借阅者与书目不得随外发声明带出",
        }
        results.append(
            {
                "area": area_id,
                "signed_list": signed,
                "required_distinct_count": demand,
                "required_machines": list(required_machines),
                "verified_machines": present,
                "met": met,
                "statement": statement,
            }
        )
    return results


def run_lottery_audit(evidence: Dict[str, Any], shift: int, required_count: int) -> Dict[str, Any]:
    """对一个夜班证据包执行完整抽签复检，返回可重放的审计报告。"""
    if evidence.get("schema") != EVIDENCE_SCHEMA:
        raise StateError(f"evidence schema 必须是 {EVIDENCE_SCHEMA}")
    permutation = evidence.get("candidate_permutation")
    if not isinstance(permutation, list):
        raise StateError("evidence.candidate_permutation 必须是封样人事后交来的完整机号排列数组")
    packets = evidence.get("review_packets") or {}
    if not isinstance(packets, dict):
        raise StateError("evidence.review_packets 必须是 机号 -> 复检材料 的对象")

    anomalies: List[Anomaly] = []
    roster = build_duty_roster(evidence, shift, anomalies=anomalies)
    eligible = [entry.machine for entry in roster if entry.eligible]
    drawn = draw_machine_ids(roster, permutation, required_count, anomalies=anomalies)

    roster_by_machine = {entry.machine: entry for entry in roster}
    # 复检员只能为点中的机号提交材料；替别的机号交包直接记异常并忽略。
    for machine_id in packets:
        if machine_id not in drawn:
            _anomaly(
                anomalies,
                "packet_for_undrawn_machine",
                machine_id,
                "复检员只能为点中的机号提交材料；该包不予采纳",
            )
    packet_results: Dict[str, Dict[str, Any]] = {}
    for machine_id in drawn:
        packet_results[machine_id] = _check_packet(
            evidence["machines"][machine_id],
            packets.get(machine_id),
            shift,
            roster_by_machine[machine_id],
            anomalies,
        )

    area_results = _settle_areas(evidence, drawn, packet_results, roster_by_machine, anomalies)

    verified_ids = sorted(mid for mid, r in packet_results.items() if r["status"] == "verified")
    missing_ids = sorted(mid for mid, r in packet_results.items() if r["status"] == "not_submitted")
    invalid_ids = sorted(mid for mid, r in packet_results.items() if r["status"] == "invalid")
    all_areas_met = all(a["met"] for a in area_results)

    # 同机同因可能在名册关账与材料复检两处各触发一次，输出时按
    # (code, machine, detail) 去重，保持审计记录干净且不失条目。
    deduped: List[Dict[str, Any]] = []
    seen: set[tuple] = set()
    for anomaly in anomalies:
        item = anomaly.as_dict()
        key = (item["code"], item["machine"], item["detail"])
        if key not in seen:
            seen.add(key)
            deduped.append(item)

    return {
        "schema": "museum-lottery-audit-report/v1",
        "shift": shift,
        "required_count": required_count,
        "roster": [entry.as_dict() for entry in roster],
        "eligible_machines": sorted(eligible),
        "candidate_permutation": list(permutation),
        "drawn_machines": drawn,
        "draw_complete": len(drawn) == required_count,
        "review_packets": [packet_results[mid] for mid in drawn],
        "verified_machines": verified_ids,
        "not_submitted_machines": missing_ids,
        "invalid_machines": invalid_ids,
        "areas": area_results,
        "all_area_statements_releasable": all_areas_met,
        "anomalies": deduped,
    }

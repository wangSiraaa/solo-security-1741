"""把更新器持久状态装配成抽签复检证据包，并从状态直接出复检材料。

与 ``audit.py`` 的分工：

- ``audit.py`` 只认证据包、不认识控制器状态，保证审查人换一套夜班流水
  （手工构造的 evidence）也能复核；
- 本模块负责从真实 ``controller-state.json`` 关账、抽机器证据、生成只含
  在役分区/装件/脱敏阅览流水的复检包。借阅者与书目在出包时就被剥离。
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

from .audit import (
    EVIDENCE_SCHEMA,
    READ_SERVICE,
    _redact_flow,
    build_duty_roster,
    draw_machine_ids,
    run_lottery_audit,
)
from .errors import StateError

# 外发机器证据允许携带的字段；device_secret 仅供同包内验签，由调用方决定
# 是否随包（问责岗与更新器同属受托方时可带，对外披露前应剔除）。
_MACHINE_EXPORT_KEYS = (
    "id",
    "label",
    "role",
    "serial",
    "device_secret",
    "area",
    "active_slot",
    "slots",
    "receipts",
    "shift_gates",
)


def machine_read_count(state: Dict[str, Any], machine_id: str, shift: int) -> int:
    """该机该班被接受的受控查阅次数（十次也只让名册占一个编号）。"""
    machine = state["machines"][machine_id]
    return sum(
        1
        for op in machine.get("field_operations", [])
        if op.get("shift") == shift
        and op.get("accepted", True)
        and (
            op.get("service") == READ_SERVICE
            or (
                op.get("service") is None
                and isinstance(op.get("operation"), str)
                and op["operation"].startswith(READ_SERVICE)
            )
        )
    )


def build_machine_evidence(state: Dict[str, Any], machine_id: str, shift: int) -> Dict[str, Any]:
    """导出一台机器该班的完整证据（含原始流水，供受托方内部验签）。"""
    if machine_id not in state.get("machines", {}):
        raise StateError(f"未知机器号: {machine_id}")
    machine = state["machines"][machine_id]
    evidence = {key: machine[key] for key in _MACHINE_EXPORT_KEYS if key in machine}
    evidence["field_operations"] = [
        op for op in machine.get("field_operations", []) if op.get("shift") == shift
    ]
    return evidence


def build_review_packet(state: Dict[str, Any], machine_id: str, shift: int) -> Dict[str, Any]:
    """复检员为点中机号出的材料：在役分区、装件摘要、脱敏阅览流水。

    剥离 operator（借阅办理人）与 operation（含卡号/书目），外发声明和
    复检包都无法回溯到具体借阅者或书目。
    """
    if machine_id not in state.get("machines", {}):
        raise StateError(f"未知机器号: {machine_id}")
    machine = state["machines"][machine_id]
    active_slot = machine["active_slot"]
    slot = machine["slots"][active_slot]
    shift_reads = [
        op
        for op in machine.get("field_operations", [])
        if op.get("shift") == shift and op.get("accepted", True) and op.get("service") == READ_SERVICE
    ]
    return {
        "schema": "museum-review-evidence/v1",
        "machine": machine_id,
        "shift": shift,
        "active_slot": active_slot,
        "slot_generation": slot["generation"],
        "package_set_digest": slot["set_digest"],
        "read_flow": [_redact_flow(op) for op in shift_reads],
        "read_count": len(shift_reads),
    }


def build_evidence(
    state: Dict[str, Any],
    shift: int,
    candidate_permutation: Sequence[str],
    area_lists: Sequence[Dict[str, Any]],
    *,
    review_packets: Optional[Dict[str, Dict[str, Any]]] = None,
    include_secrets: bool = True,
    drawn_machines: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """关账后装配完整证据包。

    ``candidate_permutation`` 是封样人在名册关账后才交来的完整候选机号
    排列；本函数不提前读取它来决定名册内容，名册只来自夜班流水。
    给 ``drawn_machines`` 传抽签结果时，会一并为这些点中机号附上脱敏复检
    材料（模拟问责岗把材料随证据包交齐的情形）。
    """
    machines_evidence: Dict[str, Any] = {}
    for machine_id, machine in state.get("machines", {}).items():
        exported = build_machine_evidence(state, machine_id, shift)
        if not include_secrets:
            exported.pop("device_secret", None)
        machines_evidence[machine_id] = exported
    packets = dict(review_packets or {})
    for machine_id in drawn_machines or []:
        packets.setdefault(machine_id, build_review_packet(state, machine_id, shift))
    return {
        "schema": EVIDENCE_SCHEMA,
        "audit_shift": shift,
        "machines": machines_evidence,
        "candidate_permutation": list(candidate_permutation),
        "area_lists": list(area_lists),
        "review_packets": packets,
    }


def audit_from_state(
    state: Dict[str, Any],
    shift: int,
    required_count: int,
    candidate_permutation: Sequence[str],
    area_lists: Sequence[Dict[str, Any]],
    *,
    submitted_machines: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """一条命令完成：关账 → 抽签 → 为点中且实际交料的机号出包 → 复检。

    ``submitted_machines`` 为 None 时视为所有点中机号材料俱全；传入机号
    序列则只给这些机号交料，其余照实记 not_submitted，不递补。
    """
    roster = build_duty_roster(build_evidence(state, shift, candidate_permutation, area_lists), shift)
    drawn = draw_machine_ids(roster, candidate_permutation, required_count)
    if submitted_machines is None:
        submitted = set(drawn)
    else:
        submitted = set(submitted_machines)
    packets = {
        machine_id: build_review_packet(state, machine_id, shift)
        for machine_id in drawn
        if machine_id in submitted
    }
    evidence = build_evidence(state, shift, candidate_permutation, area_lists, review_packets=packets)
    return run_lottery_audit(evidence, shift, required_count)

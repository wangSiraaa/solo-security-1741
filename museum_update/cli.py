from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from . import controller
from .audit import run_lottery_audit
from .errors import CtlError, PowerCut
from .evidence import audit_from_state, build_evidence, build_review_packet
from .packages import verify_package
from .report import (
    format_all_markdown,
    format_machine_report,
    format_overview,
    format_shift_records,
    shift_rows,
)
from .store import Store


def _load_json_file(path: str | Path) -> Dict[str, Any]:
    p = Path(path)
    try:
        value = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CtlError(f"输入文件不存在: {p}") from exc
    except json.JSONDecodeError as exc:
        raise CtlError(f"输入 JSON 无效 {p}: {exc}") from exc
    if not isinstance(value, dict):
        raise CtlError(f"输入文件顶层必须是 JSON 对象: {p}")
    return value


def _store(args: argparse.Namespace) -> Store:
    return Store(args.state_dir)


def _load_state(store: Store) -> Dict[str, Any]:
    try:
        return store.load()
    except FileNotFoundError as exc:
        raise CtlError(str(exc)) from exc


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def cmd_init(args: argparse.Namespace) -> int:
    store = _store(args)
    controller.initialize_state(
        store,
        force=args.force,
        deadline_shift=args.deadline_shift,
        package_dir=args.package,
    )
    print(format_overview(store.load()))
    print(f"\n持久状态: {store.state_path}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    pkg = verify_package(args.package)
    print(f"✅ 批准包核对通过: {pkg.order_id} 第{pkg.generation}代")
    print(f"   文件数={len(pkg.file_digests)} 组件数={len(pkg.components)}")
    print(f"   整套摘要={pkg.set_digest}")
    if args.json:
        _print_json(
            {
                "order_id": pkg.order_id,
                "generation": pkg.generation,
                "set_digest": pkg.set_digest,
                "file_digests": pkg.file_digests,
                "components": pkg.components,
            }
        )
    return 0


def cmd_install(args: argparse.Namespace) -> int:
    store = _store(args)
    state = _load_state(store)
    order = _load_json_file(args.order)
    try:
        record = controller.install_order(
            store,
            state,
            order,
            base_dir=Path.cwd(),
            power_loss_after=args.power_loss_after,
        )
    except PowerCut as cut:
        print(f"⚡ 模拟掉电发生在持久化阶段 `{cut.phase}` 之后；进度已落盘。")
        print(f"   重新上电后运行: python -m museum_update --state-dir {store.root} resume")
        return cut.exit_code
    print(f"✅ 安装单 {record['id']} 已完成写槽和切换，当前阶段={record['phase']}")
    print(format_overview(store.load()))
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    store = _store(args)
    state = _load_state(store)
    orders = controller.resume_pending(store, state, args.machine)
    if not orders:
        print("没有未完成的持久安装单。")
    else:
        for order in orders:
            print(f"🔁 已接续 {order['id']} / {order['machine']}: {order['status']} ({order['phase']})")
    print(format_overview(store.load()))
    return 0


def cmd_boot(args: argparse.Namespace) -> int:
    store = _store(args)
    state = _load_state(store)
    request = _load_json_file(args.input) if args.input else {}
    machine_id = args.machine or request.get("machine")
    if not machine_id:
        raise CtlError("boot 需要机器号，或在 --input JSON 中提供 machine")
    result = args.result or request.get("result", "pass")
    if result not in ("pass", "fail"):
        raise CtlError("开机输入 result 只能是 pass 或 fail")
    note = args.note or request.get("note", "")
    slot = args.slot or request.get("slot")
    receipt_path = args.receipt or request.get("receipt")
    receipt_data = _load_json_file(receipt_path) if receipt_path else None
    outcome = controller.boot_machine(
        store,
        state,
        machine_id,
        result,
        note=note,
        receipt_data=receipt_data,
        slot=slot,
    )
    fresh = store.load()
    if args.json:
        _print_json(outcome)
    elif outcome.get("blocked"):
        print(f"⛔ 开机被阻止: {outcome['reason']}")
    elif outcome.get("rolled_back"):
        print("↩️ 试启失败后已按持久回退条件恢复到旧槽，恢复自检通过。")
    elif outcome.get("disabled"):
        print(f"🛑 试启失败且不能原地恢复: {outcome.get('reason')}")
    else:
        print("✅ 开机自检回执已记录。")
    if not args.json:
        print(format_machine_report(fresh, machine_id))
    return 0 if not outcome.get("blocked") else 3


def cmd_commit(args: argparse.Namespace) -> int:
    store = _store(args)
    state = _load_state(store)
    decision = controller.burn_bridge(
        store,
        state,
        args.machine,
        by=args.by,
        reason=args.reason,
        required_good_receipts=args.required_receipts,
        accept_early_risk=args.accept_early_risk,
    )
    if args.json:
        _print_json(decision)
    else:
        print(f"🔥 {args.machine} 已作出不可逆承诺，最低代次={decision['new_min_boot_generation']}。")
        print(format_machine_report(store.load(), args.machine))
    return 0


def cmd_advance(args: argparse.Namespace) -> int:
    store = _store(args)
    state = _load_state(store)
    shift = controller.advance_shift(store, state, args.by)
    print(f"🕘 已前进到第 {shift} 班。")
    print(format_overview(store.load()))
    return 0


def cmd_reconcile(args: argparse.Namespace) -> int:
    store = _store(args)
    state = _load_state(store)
    results = controller.reconcile_deadline(store, state, by=args.by)
    if args.json:
        _print_json(results)
    else:
        for r in results:
            print(f"- {r['machine']}: {r['action']}")
        print(format_overview(store.load()))
    return 0


def cmd_operate(args: argparse.Namespace) -> int:
    store = _store(args)
    state = _load_state(store)
    record = controller.field_operation(
        store, state, args.machine, args.operation, operator=args.by
    )
    if args.json:
        _print_json(record)
    else:
        print(f"🛠️ 已登记 {args.machine} 现场操作（{record['contract']}）: {args.operation}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    state = _load_state(_store(args))
    if args.json:
        _print_json(state["clock"])
    else:
        print(format_overview(state))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    state = _load_state(_store(args))
    if args.json:
        _print_json(state["machines"][args.machine])
    else:
        print(format_machine_report(state, args.machine))
    return 0


def cmd_shifts(args: argparse.Namespace) -> int:
    state = _load_state(_store(args))
    if args.json:
        _print_json(shift_rows(state, args.machine))
    else:
        print(format_shift_records(state, args.machine))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    state = _load_state(_store(args))
    print(format_all_markdown(state))
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    store = _store(args)
    state = _load_state(store)
    gate = controller.register_shift_gate(
        store, state, args.machine, phase=args.phase, by=args.by, note=args.note
    )
    if args.json:
        _print_json(gate)
    else:
        label = "开馆" if args.phase == "open" else "闭馆"
        print(f"🗝️ 已登记并签名 {args.machine} 第 {gate['shift']} 班{label}当班记录 {gate['gate_id']}")
    return 0


def cmd_register_standby(args: argparse.Namespace) -> int:
    store = _store(args)
    state = _load_state(store)
    machine = controller.register_standby_machine(
        store, state, args.machine, label=args.label, serial=args.serial
    )
    if args.json:
        _print_json({k: machine[k] for k in ("id", "label", "serial", "role", "state")})
    else:
        print(f"🧊 已登记备机 {args.machine}（{args.label}）；role=standby，无替检资格。")
    return 0


def cmd_assign_area(args: argparse.Namespace) -> int:
    store = _store(args)
    state = _load_state(store)
    machine = controller.assign_machine_area(store, state, args.machine, args.area)
    if args.json:
        _print_json({"machine": machine["id"], "area": machine["area"]})
    else:
        print(f"📍 {args.machine} 已划入辖区 {args.area}。")
    return 0


def _load_json_array(path: str | Path) -> list:
    p = Path(path)
    try:
        value = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CtlError(f"输入文件不存在: {p}") from exc
    except json.JSONDecodeError as exc:
        raise CtlError(f"输入 JSON 无效 {p}: {exc}") from exc
    if not isinstance(value, list):
        raise CtlError(f"输入文件顶层必须是 JSON 数组: {p}")
    return value


def _load_area_lists(args: argparse.Namespace) -> list[Dict[str, Any]]:
    if not args.areas:
        return []
    value = _load_json_array(args.areas)
    return value


def cmd_audit(args: argparse.Namespace) -> int:
    """对封样人交来的证据包（含完整候选排列）执行抽签复检。"""
    evidence = _load_json_file(args.evidence)
    if evidence.get("schema") != "museum-review-evidence/v1":
        raise CtlError("证据包 schema 必须是 museum-review-evidence/v1")
    shift = args.shift if args.shift is not None else evidence.get("audit_shift")
    if not isinstance(shift, int):
        raise CtlError("必须用 --shift 指定班点，或在证据包中提供 audit_shift")
    report = run_lottery_audit(evidence, shift, args.required_count)
    if args.json or args.out:
        text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
        if args.out:
            Path(args.out).write_text(text + "\n", encoding="utf-8")
            print(f"审计报告已写入 {args.out}")
        else:
            print(text)
    else:
        print(format_audit_report(report))
    return 0


def cmd_audit_state(args: argparse.Namespace) -> int:
    """直接对持久状态关账并抽签（排列与辖区约定仍由外部 JSON 提供）。"""
    store = _store(args)
    state = _load_state(store)
    permutation_doc = _load_json_file(args.permutation)
    permutation = permutation_doc.get("candidate_permutation")
    if not isinstance(permutation, list):
        raise CtlError("排列文件必须含 candidate_permutation 数组")
    area_lists = _load_area_lists(args)
    submitted = None
    if args.submitted:
        submitted = [item.strip() for item in args.submitted.split(",") if item.strip()]
    report = audit_from_state(
        state,
        args.shift,
        args.required_count,
        permutation,
        area_lists,
        submitted_machines=submitted,
    )
    if args.json:
        _print_json(report)
    else:
        print(format_audit_report(report))
    return 0


def cmd_make_packet(args: argparse.Namespace) -> int:
    """为点中机号从持久状态出一份脱敏复检材料 JSON。"""
    store = _store(args)
    state = _load_state(store)
    packet = build_review_packet(state, args.machine, args.shift)
    if args.out:
        Path(args.out).write_text(
            json.dumps(packet, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(f"复检材料已写入 {args.out}（不含借阅者/书目）")
    else:
        _print_json(packet)
    return 0


def cmd_make_evidence(args: argparse.Namespace) -> int:
    """关账后从持久状态导出完整证据包，供审查人独立重放。"""
    store = _store(args)
    state = _load_state(store)
    permutation_doc = _load_json_file(args.permutation)
    permutation = permutation_doc.get("candidate_permutation")
    if not isinstance(permutation, list):
        raise CtlError("排列文件必须含 candidate_permutation 数组")
    area_lists = _load_area_lists(args)
    drawn_machines = None
    if args.with_packets:
        from .audit import build_duty_roster, draw_machine_ids

        roster = build_duty_roster(
            build_evidence(state, args.shift, permutation, area_lists, include_secrets=not args.no_secrets),
            args.shift,
        )
        drawn_machines = draw_machine_ids(roster, permutation, args.required_count)
    evidence = build_evidence(
        state,
        args.shift,
        permutation,
        area_lists,
        include_secrets=not args.no_secrets,
        drawn_machines=drawn_machines,
    )
    text = json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"证据包已写入 {args.out}")
    else:
        print(text)
    return 0


def format_audit_report(report: Dict[str, Any]) -> str:
    lines = [
        "夜间受控查阅抽签复检报告",
        f"班点: 第 {report['shift']} 班 / 合同台数: {report['required_count']} / "
        f"抽签是否取满: {'是' if report['draw_complete'] else '否（不递补）'}",
        "",
        "关账名册（去重后每机一个编号）:",
    ]
    for entry in report["roster"]:
        verdict = "入册" if entry["eligible"] else "不收"
        reason = f"；原因={','.join(entry['exclusions'])}" if entry["exclusions"] else ""
        lines.append(
            f"  - {entry['machine']}: 当班查阅 {entry['read_count']} 次，"
            f"签名开关馆={'齐' if entry['signed_gates_complete'] else '缺'}，"
            f"区域={entry['area'] or '-'} → {verdict}{reason}"
        )
    lines += [
        "",
        f"封样排列: {', '.join(report['candidate_permutation'])}",
        f"抽中机号: {', '.join(report['drawn_machines']) or '（无）'}",
        "",
        "复检材料:",
    ]
    for packet in report["review_packets"]:
        lines.append(f"  - {packet['machine']}: {packet['status']}（查阅计数={packet['read_count']}）")
        for check in packet["checks"]:
            mark = "✅" if check["result"] == "pass" else "❌"
            detail = f"：{check['detail']}" if check["detail"] else ""
            lines.append(f"      {mark} {check['name']}{detail}")
    if not report["review_packets"]:
        lines.append("  （无机号被抽中）")
    lines.append("")
    lines.append("阅览室区域结算:")
    for area in report["areas"]:
        statement = area["statement"]["status"]
        lines.append(
            f"  - {area['area']}: 要求 {area['required_distinct_count']} 台，"
            f"核实通过 {len(area['verified_machines'])} 台 {area['verified_machines']}，"
            f"清单签名={'有效' if area['signed_list'] else '无效'} → {statement}"
        )
    if not report["areas"]:
        lines.append("  （未提供辖区清单）")
    lines.append("")
    lines.append(f"异常记录 {len(report['anomalies'])} 条:")
    for anomaly in report["anomalies"]:
        target = f"[{anomaly['machine']}] " if anomaly["machine"] else ""
        lines.append(f"  - {anomaly['code']}: {target}{anomaly['detail']}")
    if not report["anomalies"]:
        lines.append("  无")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="museum_update",
        description="虚构馆内终端双槽更新、试启回执、防回滚代次和掉电恢复控制器",
    )
    parser.add_argument("--state-dir", default=None, help="持久状态目录（默认 MUSEUM_STATE_DIR 或 ./state）")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--state-dir",
        default=argparse.SUPPRESS,
        help="持久状态目录；也可放在子命令后",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    original_add_parser = sub.add_parser

    def add_parser(*args: Any, **kwargs: Any) -> argparse.ArgumentParser:
        kwargs.setdefault("parents", []).append(common)
        return original_add_parser(*args, **kwargs)

    sub.add_parser = add_parser  # type: ignore[method-assign]

    p = sub.add_parser("init", help="初始化三台模拟机的同一起点")
    p.add_argument("--force", action="store_true")
    p.add_argument("--deadline-shift", type=int, default=3)
    p.add_argument("--package", default=None)
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("verify", help="只核对发布包")
    p.add_argument("package")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("install", help="按可修改的 JSON 安装单核对、写槽并切换试启")
    p.add_argument("order")
    p.add_argument("--power-loss-after", choices=["verified", "written", "switched"])
    p.set_defaults(func=cmd_install)

    p = sub.add_parser("resume", help="掉电后从持久安装单继续")
    p.add_argument("machine", nargs="?")
    p.set_defaults(func=cmd_resume)

    p = sub.add_parser("boot", help="模拟开机自检并提交 pass/fail 回执")
    p.add_argument("machine", nargs="?")
    p.add_argument("--input", help="可修改的开机请求 JSON；命令行参数优先")
    p.add_argument("--result", choices=["pass", "fail"], default=None)
    p.add_argument("--slot", choices=["a", "b"], help="显式指定模拟开机槽；默认优先试启槽，否则现役槽")
    p.add_argument("--note", default="")
    p.add_argument("--receipt", help="可选：提交外部回执 JSON，而不是由模拟设备生成")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_boot)

    p = sub.add_parser("commit", aliases=["burn-bridge"], help="提高最低代次，不可逆地烧掉回旧版的桥")
    p.add_argument("machine")
    p.add_argument("--by", default="maintainer")
    p.add_argument("--reason", required=True)
    p.add_argument("--required-receipts", type=int, default=2)
    p.add_argument(
        "--accept-early-risk",
        action="store_true",
        help="只有一次连续合格回执时，维护员显式承担第二次自检可能失败的风险",
    )
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_commit)

    p = sub.add_parser("advance-shift", help="前进逻辑班次")
    p.add_argument("--by", type=int, default=1)
    p.set_defaults(func=cmd_advance)

    p = sub.add_parser("reconcile", help="班点到达后强制处理旧代次和滞留试装")
    p.add_argument("--by", default="deadline-policy")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_reconcile)

    p = sub.add_parser("operate", help="登记一次现场操作")
    p.add_argument("machine")
    p.add_argument("--operation", required=True)
    p.add_argument("--by", default="field-staff")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_operate)

    p = sub.add_parser("status", help="显示三机总览")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("show", aliases=["explain", "records"], help="按机器号解释最终启动了什么")
    p.add_argument("machine")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("shifts", help="查询班次时间线，可按机器号过滤")
    p.add_argument("machine", nargs="?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_shifts)

    p = sub.add_parser("report", help="输出全部 Markdown 记录")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("gate", help="登记开馆/闭馆当班记录并由模拟设备密钥签名")
    p.add_argument("machine")
    p.add_argument("--phase", choices=["open", "close"], required=True)
    p.add_argument("--by", default="duty-librarian")
    p.add_argument("--note", default="")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_gate)

    p = sub.add_parser("register-standby", help="登记一台同型号备机（无替检资格）")
    p.add_argument("machine")
    p.add_argument("--label", required=True)
    p.add_argument("--serial", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_register_standby)

    p = sub.add_parser("assign-area", help="把机器划入阅览室辖区")
    p.add_argument("machine")
    p.add_argument("--area", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_assign_area)

    p = sub.add_parser("make-packet", help="为点中机号出脱敏复检材料（在役分区/装件/阅览流水）")
    p.add_argument("machine")
    p.add_argument("--shift", type=int, required=True)
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_make_packet)

    p = sub.add_parser("make-evidence", help="关账后导出完整证据包，供独立重放")
    p.add_argument("--shift", type=int, required=True)
    p.add_argument("--permutation", required=True, help="封样人事后交来的完整候选机号排列 JSON")
    p.add_argument("--areas", default=None, help="各阅览室签过名的区域清单 JSON")
    p.add_argument("--with-packets", action="store_true", help="同时附上点中机号的脱敏复检材料")
    p.add_argument("--required-count", type=int, default=2, help="--with-packets 时的合同抽取台数")
    p.add_argument("--no-secrets", action="store_true", help="外发前剔除设备密钥（验签需另取信任渠道）")
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_make_evidence)

    p = sub.add_parser("audit", help="对证据包执行关账名册/抽签/复检/区域结算")
    p.add_argument("evidence", help="make-evidence 或手工构造的证据包 JSON")
    p.add_argument("--required-count", type=int, required=True, help="合同规定抽取台数")
    p.add_argument("--shift", type=int, default=None)
    p.add_argument("--out", default=None, help="把机器可读报告写到文件")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("audit-state", help="直接对持久状态关账、抽签并复检")
    p.add_argument("--shift", type=int, required=True)
    p.add_argument("--required-count", type=int, required=True)
    p.add_argument("--permutation", required=True)
    p.add_argument("--areas", default=None)
    p.add_argument(
        "--submitted",
        default=None,
        help="逗号分隔的实际交料机号；不给则视为点中机号材料俱全，缺失机号记未交且不递补",
    )
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_audit_state)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.state_dir is None:
        args.state_dir = None  # Store resolves env/default
    try:
        return int(args.func(args) or 0)
    except CtlError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

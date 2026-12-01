#!/usr/bin/env python3
"""夜间抽签复检验收：用 CLI 实跑题目三套情形并保存事实记录。

情形一（题面例 1）：当班办阅为甲、乙、丙；抽签次序丁、丙、甲、乙，取 2 台。
丁只试机（备机），丙装包试启通过却没办阅，按序只能取甲、乙；两台材料俱全时，
要求看到丙/甲所在两区各 1 台的委托都能结（甲在 ROOM-A、乙在 ROOM-B）。
情形二（题面例 2）：名册不变，丙仍无查阅 → 只查甲、乙。
情形三（题面例 3）：甲的原件在见证处未入柜（材料未交），其所在区声明保持待核，
不找下一台补足。
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from demo_lib import Recorder  # noqa: E402
from museum_update.security import sign_payload  # noqa: E402

STATE = ROOT / "state" / "lottery-audit"
AUDIT_DIR = STATE / "audit"
OUT = ROOT / "records" / "lottery-audit-demo.md"
PERMUTATION = ["M4", "M3", "M1", "M2"]
ROOM_SECRETS = {"ROOM-A": "secret-room-a", "ROOM-B": "secret-room-b"}


def load_state() -> dict:
    return json.loads((STATE / "controller-state.json").read_text(encoding="utf-8"))


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def signed_area(area: str, machines, count: int) -> dict:
    payload = {
        "area": area,
        "requires_machines": list(machines),
        "required_distinct_count": count,
    }
    secret = ROOM_SECRETS[area]
    payload["signature_secret"] = secret
    payload["signature"] = sign_payload(secret, payload)
    return payload


def main() -> int:
    rec = Recorder(
        "夜间受控查阅抽签复检：关账名册、封样抽签、材料未交不递补、区域待核",
        "本记录由 `scripts/lottery_audit_demo.py` 实际执行生成；审计为纯函数，证据包可离线重放。",
    )
    shutil.rmtree(STATE, ignore_errors=True)
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)

    rec.run(["init", "--force"], state_dir=STATE, note="建立甲/乙/丙三台模拟机起点")
    rec.run(["advance-shift", "--by", "1"], state_dir=STATE, note="进入受审夜班（第 1 班）")

    # 辖区归属：甲、丙同属 ROOM-A，乙属 ROOM-B。
    for mid, area in (("M1", "ROOM-A"), ("M2", "ROOM-B"), ("M3", "ROOM-A")):
        rec.run(["assign-area", mid, "--area", area], state_dir=STATE)

    # 开馆签名当班记录。
    for mid in ("M1", "M2", "M3"):
        rec.run(["gate", mid, "--phase", "open", "--by", "lib-chen"], state_dir=STATE)

    # 受控查阅流水：甲 1 次、乙 2 次（两次仍只占一个名册编号），丙不办阅。
    rec.run(["operate", "M1", "--operation", "read-archive-card CARD-1001", "--by", "staff-lin"], state_dir=STATE)
    rec.run(["operate", "M2", "--operation", "read-archive-card CARD-1002", "--by", "staff-lin"], state_dir=STATE)
    rec.run(["operate", "M2", "--operation", "read-archive-card CARD-1003", "--by", "staff-zhao"], state_dir=STATE)

    # 丙：合格第六代写槽、试启通过并接班，但整晚没有一条查阅流水。
    rec.run(["install", "orders/M3-gen6.json"], state_dir=STATE, note="丙机装包写槽并切换试启")
    rec.run(["boot", "M3", "--result", "pass", "--note", "丙机只试机，不办现场查阅"], state_dir=STATE)

    # 丁：同型号备机；抽签次序里排第一，也必须被跳过。
    rec.run(["register-standby", "M4", "--label", "丁机", "--serial", "DING-0004"], state_dir=STATE)

    for mid in ("M1", "M2", "M3"):
        rec.run(["gate", mid, "--phase", "close", "--by", "lib-chen"], state_dir=STATE)

    state = load_state()
    m3 = state["machines"]["M3"]
    rec.check("丙机试启通过、第六代已接班", m3["active_slot"] == "b" and m3["last_boot"]["result"] == "pass")
    rec.check("丙机没有任何查阅流水", all(
        op.get("service") != "read-archive-card" for op in m3["field_operations"]
    ))
    rec.check("丁机被标记为备机", state["machines"]["M4"]["role"] == "standby")

    # 封样人在名册关账后才交来的完整候选机号排列。
    write_json(AUDIT_DIR / "permutation.json", {"candidate_permutation": PERMUTATION})
    # 阅览室签过名的区域清单：ROOM-A 要求看到丙/甲中 1 台，ROOM-B 要求看到乙 1 台。
    write_json(
        AUDIT_DIR / "areas.json",
        [signed_area("ROOM-A", ["M3", "M1"], 1), signed_area("ROOM-B", ["M2"], 1)],
    )

    # 情形一/二：丁、丙跳过，取甲、乙；两台材料俱全（默认全部交齐）。
    full = rec.run(
        [
            "audit-state", "--shift", "1", "--required-count", "2",
            "--permutation", str(AUDIT_DIR / "permutation.json"),
            "--areas", str(AUDIT_DIR / "areas.json"),
        ],
        state_dir=STATE,
        note="情形一/二：封样顺序 丁丙甲乙，材料俱全",
    )
    rec.check("抽中机号为甲、乙", "抽中机号: M1, M2" in full.stdout)
    rec.check("丁（备机/试机）被跳过", "M4" not in full.stdout.split("抽中机号")[1].splitlines()[0])
    rec.check("两台复检均为 verified", full.stdout.count(": verified") == 2)
    rec.check("两区声明均可发布", "ROOM-A: 要求 1 台，核实通过 1 台 ['M1']" in full.stdout
              and "ROOM-B: 要求 1 台，核实通过 1 台 ['M2']" in full.stdout)
    rec.check("报告不含卡号/办理人等敏感原文", "CARD-1001" not in full.stdout and "staff-lin" not in full.stdout)

    # 情形三：甲的原件在见证处未入柜——只交乙的材料；不得递补，ROOM-A 保持待核。
    missing = rec.run(
        [
            "audit-state", "--shift", "1", "--required-count", "2",
            "--permutation", str(AUDIT_DIR / "permutation.json"),
            "--areas", str(AUDIT_DIR / "areas.json"),
            "--submitted", "M2",
        ],
        state_dir=STATE,
        note="情形三：甲机材料未到，只交乙机材料",
    )
    rec.check("抽签结果不变（仍是甲乙）", "抽中机号: M1, M2" in missing.stdout)
    rec.check("甲照实记未交", "M1: not_submitted" in missing.stdout)
    rec.check("没有找下一台补足", "M3" not in missing.stdout.split("抽中机号")[1].splitlines()[0])
    rec.check("ROOM-A 声明保持待核", "ROOM-A" in missing.stdout and "pending_verification" in missing.stdout)
    rec.check("ROOM-B 仍可发布", "ROOM-B: 要求 1 台，核实通过 1 台 ['M2']" in missing.stdout)

    # 纯函数重放：导出证据包（含点中机号的脱敏复检材料），审查人离线复核。
    rec.run(
        [
            "make-evidence", "--shift", "1",
            "--permutation", str(AUDIT_DIR / "permutation.json"),
            "--areas", str(AUDIT_DIR / "areas.json"),
            "--with-packets", "--required-count", "2",
            "--out", str(AUDIT_DIR / "evidence.json"),
        ],
        state_dir=STATE,
        note="导出完整证据包（含设备密钥与点中机号复检材料，供受托方验签）",
    )
    replay = rec.run(
        ["audit", str(AUDIT_DIR / "evidence.json"), "--required-count", "2", "--shift", "1"],
        state_dir=STATE,
        note="离线重放：同一证据包得到同一份报告",
    )
    rec.check("重放抽中机号仍为甲、乙", "抽中机号: M1, M2" in replay.stdout)

    write_json(AUDIT_DIR / "alt-permutation.json", {"candidate_permutation": ["M2", "M1", "M3", "M4"]})
    alt = rec.run(
        [
            "audit-state", "--shift", "1", "--required-count", "1",
            "--permutation", str(AUDIT_DIR / "alt-permutation.json"),
            "--areas", str(AUDIT_DIR / "areas.json"),
        ],
        state_dir=STATE,
        note="复核变体：另一套抽签次序、合同只取 1 台",
    )
    rec.check("新次序下只抽中乙", "抽中机号: M2" in alt.stdout)

    rec.write(OUT)
    print(f"lottery audit transcript written: {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

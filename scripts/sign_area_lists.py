#!/usr/bin/env python3
"""给阅览室区域清单签名。

输入一个 JSON 数组（每项含 area / requires_machines / required_distinct_count
以及 signature_secret），输出带 HMAC-SHA256 signature 的清单，供
``audit`` / ``audit-state --areas`` 使用。

用法::

    python3 scripts/sign_area_lists.py inputs/lottery/areas.unsigned.json \
        --out /tmp/areas.signed.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from museum_update.security import sign_payload  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="为阅览室区域清单补 HMAC 签名")
    parser.add_argument("input", help="未签名区域清单 JSON 数组")
    parser.add_argument("--out", default=None, help="输出路径；缺省打印到标准输出")
    args = parser.parse_args()

    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise SystemExit("输入顶层必须是数组")
    signed = []
    for item in data:
        if not isinstance(item, dict) or "signature_secret" not in item:
            raise SystemExit("每个区域对象必须含 signature_secret")
        item = {k: v for k, v in item.items() if k != "signature"}
        item["signature"] = sign_payload(item["signature_secret"], item)
        signed.append(item)
    text = json.dumps(signed, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"已写入 {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

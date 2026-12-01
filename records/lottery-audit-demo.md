# 夜间受控查阅抽签复检：关账名册、封样抽签、材料未交不递补、区域待核

本记录由 `scripts/lottery_audit_demo.py` 实际执行生成；审计为纯函数，证据包可离线重放。

## 自动核对点

- ✅ 丙机试启通过、第六代已接班
- ✅ 丙机没有任何查阅流水
- ✅ 丁机被标记为备机
- ✅ 抽中机号为甲、乙
- ✅ 丁（备机/试机）被跳过
- ✅ 两台复检均为 verified
- ✅ 两区声明均可发布
- ✅ 报告不含卡号/办理人等敏感原文
- ✅ 抽签结果不变（仍是甲乙）
- ✅ 甲照实记未交
- ✅ 没有找下一台补足
- ✅ ROOM-A 声明保持待核
- ✅ ROOM-B 仍可发布
- ✅ 重放抽中机号仍为甲、乙
- ✅ 新次序下只抽中乙

## 实际命令与输出

### 建立甲/乙/丙三台模拟机起点

`$ python3 -m museum_update --state-dir <state> init --force`

```text
馆内终端本地更新控制器
逻辑班点: 第 0 班 / 统一停用点: 第 3 班 / 剩余班数: 3

机器号  名称  当前状态  现役槽/代次  试启槽  最低代次  桥  最近实际开机
------  ----  --------  -----------  ------  --------  --  ------------
M1  甲机  第六代已接班但未烧桥；后续失败仍可回退第五代  b:6代  -  5  未烧  6代/pass@班0
M2  乙机  第五代运行中（未烧桥，可回退）  a:5代  -  5  未烧  无记录
M3  丙机  第五代运行中（未烧桥，可回退）  a:5代  -  5  未烧  无记录

持久状态: /workspace/state/lottery-audit/controller-state.json
```

### 进入受审夜班（第 1 班）

`$ python3 -m museum_update --state-dir <state> advance-shift --by 1`

```text
🕘 已前进到第 1 班。
馆内终端本地更新控制器
逻辑班点: 第 1 班 / 统一停用点: 第 3 班 / 剩余班数: 2

机器号  名称  当前状态  现役槽/代次  试启槽  最低代次  桥  最近实际开机
------  ----  --------  -----------  ------  --------  --  ------------
M1  甲机  第六代已接班但未烧桥；后续失败仍可回退第五代  b:6代  -  5  未烧  6代/pass@班0
M2  乙机  第五代运行中（未烧桥，可回退）  a:5代  -  5  未烧  无记录
M3  丙机  第五代运行中（未烧桥，可回退）  a:5代  -  5  未烧  无记录
```

`$ python3 -m museum_update --state-dir <state> assign-area M1 --area ROOM-A`

```text
📍 M1 已划入辖区 ROOM-A。
```

`$ python3 -m museum_update --state-dir <state> assign-area M2 --area ROOM-B`

```text
📍 M2 已划入辖区 ROOM-B。
```

`$ python3 -m museum_update --state-dir <state> assign-area M3 --area ROOM-A`

```text
📍 M3 已划入辖区 ROOM-A。
```

`$ python3 -m museum_update --state-dir <state> gate M1 --phase open --by lib-chen`

```text
🗝️ 已登记并签名 M1 第 1 班开馆当班记录 G-M1-0001
```

`$ python3 -m museum_update --state-dir <state> gate M2 --phase open --by lib-chen`

```text
🗝️ 已登记并签名 M2 第 1 班开馆当班记录 G-M2-0002
```

`$ python3 -m museum_update --state-dir <state> gate M3 --phase open --by lib-chen`

```text
🗝️ 已登记并签名 M3 第 1 班开馆当班记录 G-M3-0003
```

`$ python3 -m museum_update --state-dir <state> operate M1 --operation read-archive-card CARD-1001 --by staff-lin`

```text
🛠️ 已登记 M1 现场操作（field-ops-v6）: read-archive-card CARD-1001
```

`$ python3 -m museum_update --state-dir <state> operate M2 --operation read-archive-card CARD-1002 --by staff-lin`

```text
🛠️ 已登记 M2 现场操作（field-ops-v5）: read-archive-card CARD-1002
```

`$ python3 -m museum_update --state-dir <state> operate M2 --operation read-archive-card CARD-1003 --by staff-zhao`

```text
🛠️ 已登记 M2 现场操作（field-ops-v5）: read-archive-card CARD-1003
```

### 丙机装包写槽并切换试启

`$ python3 -m museum_update --state-dir <state> install orders/M3-gen6.json`

```text
✅ 安装单 TICKET-M3-G6-001 已完成写槽和切换，当前阶段=awaiting_boot
馆内终端本地更新控制器
逻辑班点: 第 1 班 / 统一停用点: 第 3 班 / 剩余班数: 2

机器号  名称  当前状态  现役槽/代次  试启槽  最低代次  桥  最近实际开机
------  ----  --------  -----------  ------  --------  --  ------------
M1  甲机  第六代已接班但未烧桥；后续失败仍可回退第五代  b:6代  -  5  未烧  6代/pass@班0
M2  乙机  第五代运行中（未烧桥，可回退）  a:5代  -  5  未烧  无记录
M3  丙机  第六代已切为试启槽，等待开机自检  a:5代  b  5  未烧  无记录
```

`$ python3 -m museum_update --state-dir <state> boot M3 --result pass --note 丙机只试机，不办现场查阅`

```text
✅ 开机自检回执已记录。
# M3（丙机 / BING-0003）

- 当前状态: **第六代已接班但未烧桥；后续失败仍可回退第五代** (`gen6_active_uncommitted`)
- 解释: M3 最近实际启动第 6 代且自检合格，但尚未烧桥；第 5 代仍可按条件回退。
- 班点: 第 1 班；距第 3 班停用点还有 2 个计数单位
- 启动槽: active=b, trial=-, rollback=a
  - a: 第5代, status=good, last_result=pass, set=sha256:c7a665b226ace8ac3…
  - b: 第6代, status=good, last_result=pass, set=sha256:c168f6d09fc1ba243…
- 最低可启动代次: 5（单调上升）；回旧版桥: 仍在
- 第 5 代在当前班点是否还能启动: 是
- 连续合格自检: 1
- 有据可查的回退条件:
  - 仅当 a 槽第五代摘要完好、自检为 good、最低代次 <=5，且未到第 3 班停用点时，才允许原地回退。
- 已经见到的失败: 无

## 历次试启动/恢复回执
- R-M3-0002 班1 b槽 第6代 boot_self_check=pass (sig 0cbf163d99b2…)；丙机只试机，不办现场查阅

## 班次时间线
- 班1 #6 [area_assigned] M3 划入阅览室辖区 ROOM-A。
- 班1 #9 [shift_gate_open] 已登记并签名 M3 第 1 班开馆当班记录。
- 班1 #13 [install_verified] 安装单 TICKET-M3-G6-001 的字节、代次、组件清单和批准摘要核对通过。
- 班1 #14 [slot_written] 第 6 代已写入 b 槽并逐文件复核；写文件不等于接班。
- 班1 #15 [slot_switched] 启动选择器已设为 b 槽一次性试启；尚需开机自检回执。
- 班1 #16 [boot_pass] 第 6 代在 b 槽自检通过（连续合格 1 次）。
- 班1 #17 [takeover_registered] 非现役 b 槽开机合格，已登记第 6 代接班；旧 a 槽保留为原地回退。
```

`$ python3 -m museum_update --state-dir <state> register-standby M4 --label 丁机 --serial DING-0004`

```text
🧊 已登记备机 M4（丁机）；role=standby，无替检资格。
```

`$ python3 -m museum_update --state-dir <state> gate M1 --phase close --by lib-chen`

```text
🗝️ 已登记并签名 M1 第 1 班闭馆当班记录 G-M1-0004
```

`$ python3 -m museum_update --state-dir <state> gate M2 --phase close --by lib-chen`

```text
🗝️ 已登记并签名 M2 第 1 班闭馆当班记录 G-M2-0005
```

`$ python3 -m museum_update --state-dir <state> gate M3 --phase close --by lib-chen`

```text
🗝️ 已登记并签名 M3 第 1 班闭馆当班记录 G-M3-0006
```

### 情形一/二：封样顺序 丁丙甲乙，材料俱全

`$ python3 -m museum_update --state-dir <state> audit-state --shift 1 --required-count 2 --permutation /workspace/state/lottery-audit/audit/permutation.json --areas /workspace/state/lottery-audit/audit/areas.json`

```text
夜间受控查阅抽签复检报告
班点: 第 1 班 / 合同台数: 2 / 抽签是否取满: 是

关账名册（去重后每机一个编号）:
  - M1: 当班查阅 1 次，签名开关馆=齐，区域=ROOM-A → 入册
  - M2: 当班查阅 2 次，签名开关馆=齐，区域=ROOM-B → 入册
  - M3: 当班查阅 0 次，签名开关馆=齐，区域=ROOM-A → 不收；原因=no_accepted_read_service_this_shift
  - M4: 当班查阅 0 次，签名开关馆=缺，区域=- → 不收；原因=standby_machine_has_no_substitution_eligibility,no_accepted_read_service_this_shift,signed_gate_records_incomplete

封样排列: M4, M3, M1, M2
抽中机号: M1, M2

复检材料:
  - M1: verified（查阅计数=1）
      ✅ packet_schema_and_minimization
      ✅ packet_machine_matches_draw：包内机号='M1'
      ✅ packet_shift_matches_audit：包内班点=1
      ✅ active_slot_matches_controller：复检在役分区='b'，更新器现役槽='b'
      ✅ slot_generation_matches_controller：复检代次=6，更新器代次=6
      ✅ package_set_digest_matches_slot：装件整套摘要必须与在役槽内材料逐文件摘要集一致
      ✅ read_flow_matches_journal：阅览流水必须与更新器夜班流水逐条一致（且已脱敏）
      ✅ read_count_matches_distinct_journal：复检计数=1，关账计数=1（一台十次仍只占一个编号）
      ✅ signed_open_close_gates_present
      ✅ active_slot_boot_basis_signed：在役槽须有合格开机依据（签名回执或出厂完好槽位自检），且本班回执签名均可验
  - M2: verified（查阅计数=2）
      ✅ packet_schema_and_minimization
      ✅ packet_machine_matches_draw：包内机号='M2'
      ✅ packet_shift_matches_audit：包内班点=1
      ✅ active_slot_matches_controller：复检在役分区='a'，更新器现役槽='a'
      ✅ slot_generation_matches_controller：复检代次=5，更新器代次=5
      ✅ package_set_digest_matches_slot：装件整套摘要必须与在役槽内材料逐文件摘要集一致
      ✅ read_flow_matches_journal：阅览流水必须与更新器夜班流水逐条一致（且已脱敏）
      ✅ read_count_matches_distinct_journal：复检计数=2，关账计数=2（一台十次仍只占一个编号）
      ✅ signed_open_close_gates_present
      ✅ active_slot_boot_basis_signed：在役槽须有合格开机依据（签名回执或出厂完好槽位自检），且本班回执签名均可验

阅览室区域结算:
  - ROOM-A: 要求 1 台，核实通过 1 台 ['M1']，清单签名=有效 → releasable
  - ROOM-B: 要求 1 台，核实通过 1 台 ['M2']，清单签名=有效 → releasable

异常记录 4 条:
  - roster_exclusion: [M3] 第 1 班不关入名册：no_accepted_read_service_this_shift
  - missing_signed_gate: [M4] 缺少第 1 班 open 签过名的当班记录
  - missing_signed_gate: [M4] 缺少第 1 班 close 签过名的当班记录
  - roster_exclusion: [M4] 第 1 班不关入名册：standby_machine_has_no_substitution_eligibility, no_accepted_read_service_this_shift, signed_gate_records_incomplete
```

### 情形三：甲机材料未到，只交乙机材料

`$ python3 -m museum_update --state-dir <state> audit-state --shift 1 --required-count 2 --permutation /workspace/state/lottery-audit/audit/permutation.json --areas /workspace/state/lottery-audit/audit/areas.json --submitted M2`

```text
夜间受控查阅抽签复检报告
班点: 第 1 班 / 合同台数: 2 / 抽签是否取满: 是

关账名册（去重后每机一个编号）:
  - M1: 当班查阅 1 次，签名开关馆=齐，区域=ROOM-A → 入册
  - M2: 当班查阅 2 次，签名开关馆=齐，区域=ROOM-B → 入册
  - M3: 当班查阅 0 次，签名开关馆=齐，区域=ROOM-A → 不收；原因=no_accepted_read_service_this_shift
  - M4: 当班查阅 0 次，签名开关馆=缺，区域=- → 不收；原因=standby_machine_has_no_substitution_eligibility,no_accepted_read_service_this_shift,signed_gate_records_incomplete

封样排列: M4, M3, M1, M2
抽中机号: M1, M2

复检材料:
  - M1: not_submitted（查阅计数=0）
  - M2: verified（查阅计数=2）
      ✅ packet_schema_and_minimization
      ✅ packet_machine_matches_draw：包内机号='M2'
      ✅ packet_shift_matches_audit：包内班点=1
      ✅ active_slot_matches_controller：复检在役分区='a'，更新器现役槽='a'
      ✅ slot_generation_matches_controller：复检代次=5，更新器代次=5
      ✅ package_set_digest_matches_slot：装件整套摘要必须与在役槽内材料逐文件摘要集一致
      ✅ read_flow_matches_journal：阅览流水必须与更新器夜班流水逐条一致（且已脱敏）
      ✅ read_count_matches_distinct_journal：复检计数=2，关账计数=2（一台十次仍只占一个编号）
      ✅ signed_open_close_gates_present
      ✅ active_slot_boot_basis_signed：在役槽须有合格开机依据（签名回执或出厂完好槽位自检），且本班回执签名均可验

阅览室区域结算:
  - ROOM-A: 要求 1 台，核实通过 0 台 []，清单签名=有效 → pending_verification
  - ROOM-B: 要求 1 台，核实通过 1 台 ['M2']，清单签名=有效 → releasable

异常记录 6 条:
  - roster_exclusion: [M3] 第 1 班不关入名册：no_accepted_read_service_this_shift
  - missing_signed_gate: [M4] 缺少第 1 班 open 签过名的当班记录
  - missing_signed_gate: [M4] 缺少第 1 班 close 签过名的当班记录
  - roster_exclusion: [M4] 第 1 班不关入名册：standby_machine_has_no_substitution_eligibility, no_accepted_read_service_this_shift, signed_gate_records_incomplete
  - evidence_not_submitted: [M1] 点中机号的复检材料未到；照实记未交，不找下一台补足
  - area_demand_unmet: [ROOM-A] 要求看到 1 台不同机器，实际核实通过 0 台：[]；声明保持待核
```

### 导出完整证据包（含设备密钥与点中机号复检材料，供受托方验签）

`$ python3 -m museum_update --state-dir <state> make-evidence --shift 1 --permutation /workspace/state/lottery-audit/audit/permutation.json --areas /workspace/state/lottery-audit/audit/areas.json --with-packets --required-count 2 --out /workspace/state/lottery-audit/audit/evidence.json`

```text
证据包已写入 /workspace/state/lottery-audit/audit/evidence.json
```

### 离线重放：同一证据包得到同一份报告

`$ python3 -m museum_update --state-dir <state> audit /workspace/state/lottery-audit/audit/evidence.json --required-count 2 --shift 1`

```text
夜间受控查阅抽签复检报告
班点: 第 1 班 / 合同台数: 2 / 抽签是否取满: 是

关账名册（去重后每机一个编号）:
  - M1: 当班查阅 1 次，签名开关馆=齐，区域=ROOM-A → 入册
  - M2: 当班查阅 2 次，签名开关馆=齐，区域=ROOM-B → 入册
  - M3: 当班查阅 0 次，签名开关馆=齐，区域=ROOM-A → 不收；原因=no_accepted_read_service_this_shift
  - M4: 当班查阅 0 次，签名开关馆=缺，区域=- → 不收；原因=standby_machine_has_no_substitution_eligibility,no_accepted_read_service_this_shift,signed_gate_records_incomplete

封样排列: M4, M3, M1, M2
抽中机号: M1, M2

复检材料:
  - M1: verified（查阅计数=1）
      ✅ packet_schema_and_minimization
      ✅ packet_machine_matches_draw：包内机号='M1'
      ✅ packet_shift_matches_audit：包内班点=1
      ✅ active_slot_matches_controller：复检在役分区='b'，更新器现役槽='b'
      ✅ slot_generation_matches_controller：复检代次=6，更新器代次=6
      ✅ package_set_digest_matches_slot：装件整套摘要必须与在役槽内材料逐文件摘要集一致
      ✅ read_flow_matches_journal：阅览流水必须与更新器夜班流水逐条一致（且已脱敏）
      ✅ read_count_matches_distinct_journal：复检计数=1，关账计数=1（一台十次仍只占一个编号）
      ✅ signed_open_close_gates_present
      ✅ active_slot_boot_basis_signed：在役槽须有合格开机依据（签名回执或出厂完好槽位自检），且本班回执签名均可验
  - M2: verified（查阅计数=2）
      ✅ packet_schema_and_minimization
      ✅ packet_machine_matches_draw：包内机号='M2'
      ✅ packet_shift_matches_audit：包内班点=1
      ✅ active_slot_matches_controller：复检在役分区='a'，更新器现役槽='a'
      ✅ slot_generation_matches_controller：复检代次=5，更新器代次=5
      ✅ package_set_digest_matches_slot：装件整套摘要必须与在役槽内材料逐文件摘要集一致
      ✅ read_flow_matches_journal：阅览流水必须与更新器夜班流水逐条一致（且已脱敏）
      ✅ read_count_matches_distinct_journal：复检计数=2，关账计数=2（一台十次仍只占一个编号）
      ✅ signed_open_close_gates_present
      ✅ active_slot_boot_basis_signed：在役槽须有合格开机依据（签名回执或出厂完好槽位自检），且本班回执签名均可验

阅览室区域结算:
  - ROOM-A: 要求 1 台，核实通过 1 台 ['M1']，清单签名=有效 → releasable
  - ROOM-B: 要求 1 台，核实通过 1 台 ['M2']，清单签名=有效 → releasable

异常记录 4 条:
  - roster_exclusion: [M3] 第 1 班不关入名册：no_accepted_read_service_this_shift
  - missing_signed_gate: [M4] 缺少第 1 班 open 签过名的当班记录
  - missing_signed_gate: [M4] 缺少第 1 班 close 签过名的当班记录
  - roster_exclusion: [M4] 第 1 班不关入名册：standby_machine_has_no_substitution_eligibility, no_accepted_read_service_this_shift, signed_gate_records_incomplete
```

### 复核变体：另一套抽签次序、合同只取 1 台

`$ python3 -m museum_update --state-dir <state> audit-state --shift 1 --required-count 1 --permutation /workspace/state/lottery-audit/audit/alt-permutation.json --areas /workspace/state/lottery-audit/audit/areas.json`

```text
夜间受控查阅抽签复检报告
班点: 第 1 班 / 合同台数: 1 / 抽签是否取满: 是

关账名册（去重后每机一个编号）:
  - M1: 当班查阅 1 次，签名开关馆=齐，区域=ROOM-A → 入册
  - M2: 当班查阅 2 次，签名开关馆=齐，区域=ROOM-B → 入册
  - M3: 当班查阅 0 次，签名开关馆=齐，区域=ROOM-A → 不收；原因=no_accepted_read_service_this_shift
  - M4: 当班查阅 0 次，签名开关馆=缺，区域=- → 不收；原因=standby_machine_has_no_substitution_eligibility,no_accepted_read_service_this_shift,signed_gate_records_incomplete

封样排列: M2, M1, M3, M4
抽中机号: M2

复检材料:
  - M2: verified（查阅计数=2）
      ✅ packet_schema_and_minimization
      ✅ packet_machine_matches_draw：包内机号='M2'
      ✅ packet_shift_matches_audit：包内班点=1
      ✅ active_slot_matches_controller：复检在役分区='a'，更新器现役槽='a'
      ✅ slot_generation_matches_controller：复检代次=5，更新器代次=5
      ✅ package_set_digest_matches_slot：装件整套摘要必须与在役槽内材料逐文件摘要集一致
      ✅ read_flow_matches_journal：阅览流水必须与更新器夜班流水逐条一致（且已脱敏）
      ✅ read_count_matches_distinct_journal：复检计数=2，关账计数=2（一台十次仍只占一个编号）
      ✅ signed_open_close_gates_present
      ✅ active_slot_boot_basis_signed：在役槽须有合格开机依据（签名回执或出厂完好槽位自检），且本班回执签名均可验

阅览室区域结算:
  - ROOM-A: 要求 1 台，核实通过 0 台 []，清单签名=有效 → pending_verification
  - ROOM-B: 要求 1 台，核实通过 1 台 ['M2']，清单签名=有效 → releasable

异常记录 5 条:
  - roster_exclusion: [M3] 第 1 班不关入名册：no_accepted_read_service_this_shift
  - missing_signed_gate: [M4] 缺少第 1 班 open 签过名的当班记录
  - missing_signed_gate: [M4] 缺少第 1 班 close 签过名的当班记录
  - roster_exclusion: [M4] 第 1 班不关入名册：standby_machine_has_no_substitution_eligibility, no_accepted_read_service_this_shift, signed_gate_records_incomplete
  - area_demand_unmet: [ROOM-A] 要求看到 1 台不同机器，实际核实通过 0 台：[]；声明保持待核
```

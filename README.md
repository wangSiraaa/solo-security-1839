# 值班磁带发行与恢复终端

## 先回答问题

一卷恢复带尾部读坏时，**可以安全提前启用的是已经完整到达、并通过受托封条器回执核验的联系人缩写表 `contacts`**。

值班表 `duty` 不能单独按新柜号值班：它的发行头精确钉住了对应柜号表 `lockers` 的完整 SHA-256 摘要。若接收端只有旧代柜号表，即使新值班表本身已验签，也只能保存为“已验证但未挂载/被依赖阻塞”，查询端不会把它和旧柜号错误连接。

这里实现的是题目允许的第二种办法：**独立内容尽早挂载，依赖组到齐后整体切换**。已经验签、挂载、复制或写入审计链的部分交付，不会因为后来发现带尾错误而被回滚、删除或解释成“从未发出/复制过”。

## 可独立挂载边界

| 资料 | 边界 | 服务方式 |
|---|---|---|
| `contacts` 联系人缩写表 | 无依赖，可独立挂载 | 按 `person_id` 或姓名查缩写；缺尾时的救急资料 |
| `lockers` 柜号对应表 | 自身可验签/保存；作为值班依赖时必须与值班表精确成组 | 柜号 ID → 柜号文本 |
| `duty` 值班表 | 头中包含 `lockers` 的 `artifact_id/generation/batch/digest` | 只有本地存在同一摘要、未撤销且未被旧代锁阻止时，才与柜号表一起挂载 |

联系人表通过稳定的 `person_id` 与值班表连接，因此可以在不破坏旧值班组柜号依赖的情况下提前更新。值班表对柜号表使用**完整摘要钉死**，不是只比表名或代号，所以另一批次的同名柜号表不能混入本批值班。

## 磁带与回执格式

磁带是顺序 JSONL 小记录。每个表为一组：

1. `head`：批次、种类、代号、列、行数、正文哈希、依赖钉；
2. 若干 `line`：顺序到达的短文本 CSV 记录；
3. `receipt`：题内测试封条器对该制品摘要出具的 HMAC-SHA256 核验回执。

封条器实现见 `duty_tape/sealer.py`，默认使用公开测试密钥
`duty-tape-public-test-sealer-key-v1`。这只用于本题的公开测试回执；生产环境应把 HMAC 测试封条器替换成真正的受托签名设备/非对称签名。

恢复端在见到合法回执前不会把制品投入服务。改一条正文会导致正文哈希、制品摘要和回执全部对不上；把另一批次的完整同名制品整片换入虽然可能带有该批次的合法回执，但其摘要不等于本批值班表钉住的依赖，仍不能成本批依赖。也可以在 `feed --expected-batch BATCH` 时更早拒绝外批次记录。

## 状态目录

```text
state/
  tmp/
    staging/         # 未终验的分段重组，可随时删除
    feed-buffer.bin  # 最后一个不完整 JSON 行，也可删除后重发
  store/artifacts/   # 已验签制品和回执，提交事实
  catalogs/cat-*/    # 每次切换生成的不可变目录
  current -> ...     # 原子替换的符号链接，查询端只看这里
  pins.json          # 例如把 lockers 锁在旧摘要/旧代
  revocations.jsonl  # 合法撤销回执
  ledger.jsonl       # 哈希链、只追加的挂载/复制/撤销/清临时区事件
```

`tmp/` 随时可清空；已验签表在 `store/`，正式查询只经过原子切换后的 `current/`。审计账本是带 `prev_hash/event_hash` 的只追加哈希链，可用 `history --verify` 校验。

## 运行公开测试

无需第三方依赖：

```bash
python3 -m unittest discover -s tests -v
python3 demo.py
```

测试覆盖：

- 分段投入、任意字节边界、退出后重开；
- 带尾损坏后只提前启用联系人缩写表；
- 清空临时区不影响已挂载表；
- 修复后恢复正确完整卷并真正切换到新柜号；
- 另一批次同名记录/篡改记录不能作为本批依赖；
- 柜号目录锁旧代时，已验证新值班表保持阻塞；
- 完整且可切换的普通卷能挂上并返回缩写与新柜号；
- 复制事件和导出的副本在撤销后仍存在，撤销只对本终端后续读取产生效力。

## CLI 速览

从示例表发行一卷：

```bash
./duty-tape --root /tmp/duty-state issue \
  --batch B-2026-11-27 \
  --contacts examples/new/contacts.csv:3 \
  --lockers  examples/new/lockers.csv:2 \
  --duty     examples/new/duty.csv:7 \
  --out /tmp/full.jsonl
```

分段恢复时可反复执行 `feed`；每次命令结束都相当于关闭并重开程序，状态在磁盘上：

```bash
./duty-tape --root /tmp/duty-state feed --tape part-01.jsonl
./duty-tape --root /tmp/duty-state feed --tape part-02.jsonl
./duty-tape --root /tmp/duty-state status
```

真实查询端：

```bash
./duty-tape --root /tmp/duty-state query abbreviation 'Chen An'
./duty-tape --root /tmp/duty-state query person 'Chen An' --date 2026-11-27
./duty-tape --root /tmp/duty-state query duty 2026-11-27

# 可选 HTTP/JSON 查询端点
./duty-tape --root /tmp/duty-state serve --host 127.0.0.1 --port 8765
# /health, /v1/abbreviation?name=..., /v1/person?name=...&date=..., /v1/duty?date=...
```

记录带尾事故并清空临时区：

```bash
./duty-tape --root /tmp/duty-state tail-failed --note 'CRC error'
./duty-tape --root /tmp/duty-state clear-tmp
```

把柜号表锁在当前旧代：

```bash
OLD_DIGEST=$(./duty-tape --root /tmp/duty-old status |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["active"]["lockers"]["digest"])')
./duty-tape --root /tmp/duty-old pin --kind lockers --digest "$OLD_DIGEST"
```

此后喂入正确新卷，`status.duty_readiness` 会说明新值班表缺少被钉住的精确柜号摘要或被旧代锁阻止；查询仍只返回旧柜号。新终端不设锁，或对操作上允许切换的终端执行 `unpin --kind lockers` 后，完整正确卷会原子挂载。

复制与撤销：

```bash
./duty-tape --root /tmp/duty-state export --kind contacts --to /tmp/desk-2/
./duty-tape --root /tmp/duty-state new-revocation \
  --artifact-digest sha256:... --reason leaked --out /tmp/rev.json
./duty-tape --root /tmp/duty-state revoke --file /tmp/rev.json
./duty-tape --root /tmp/duty-state history --verify
```

撤销令是后续效力控制和追加审计事件，不是历史橡皮擦：已复制到其他值班台的文件不会被本程序删除，`table_copied/external_copy_noticed` 事件也仍在哈希链账本中。

## 涉密用柜重岗争议受理（新增 `duty_tape.dispute`）

针对“同一人是否在同一拍串了两处互斥实柜”的申诉，新增了独立于磁带挂载视图的争议台。它仍复用本仓库的规范 JSON、HMAC 测试封条和只追加哈希账本思路，但证据对象是门房自留的接班/离班回条、启用中的拍级点名表和实地柜图版本。

### 外馆最终能拿到哪段证明

外馆**不能拿到包含全部拍和绝对员号的原始回条包**。程序只放行授权区间内的最小证明，二选一实现（本仓库两种都实现并测试）：

1. **共认可见证岗新签函（`witness`）**：见证岗核验内部冲突后，签发最少字段的 `witness-conflict-letter/v1`。外馆无须持有原回条，只需验见证署名并对照实地柜图。函中只有申请内别名、日期、授权拍窗口、两个实柜定位、柜图/回条可查引用和见证签名。
2. **两侧门房配套短联（`coupons`）**：甲、乙门房分别在真实回条摘要上签出 `gate-short-coupon/v1`，两张短联共用 `pair_id/case_id/beat/person_alias`，并裁剪到申诉方获授权的 `[3,4)` 第三拍窗口。申诉方逐张验签；中心见证席缺岗不影响该法收证。老式门房未作短联时，必须先补签或留待，不能用旧回条替代短联投递。

正常合成案中，甲回条覆盖 inclusive 第 1–4 拍（归一化半开区间 `[1,5)`），乙回条覆盖第 3–5 拍（`[3,6)`），内部相遇区间为 `[3,5)`（第 3、4 拍）。申诉方对两柜都只有“第三拍到下一拍”的 `[3,4)` 授权，因此对外通知只包含 **beat 3**；第 4 拍和绝对员号 `E-7741` 只留在值班席内部评估/审计中。

### 受理与判定规则

- 申诉台独立登记请求方、每个柜位/日期/拍窗口的查看授权、最迟办结拍和可做第三方签认的见证/门房。
- 先验签并核对启用点名表与门房回条；有排班但没有可核验真实到岗件时，状态为 `materials_required`，只回“资料待补”，不推断冲突。
- 回条按 `(员工内部号, 实柜物理 ID)` 分组；同一实柜上重叠/重复回条合并为一个在岗区间。**柜号文本或显示名相同不等于同一实柜**；柜图按 `graph_id/version` 保存，逻辑柜号在新版图中可指向另一个物理柜。
- 只有当前启用柜图把两个物理柜列为互斥，且同一内部员工的合并区间相交，才形成冲突。
- 发出前重新检查请求方对冲突涉及的**两个柜**在该拍的当前有效授权、办结拍和签证条件。旧授权、已撤销授权、已换柜图或已失效签函都不能寄出。
- 所有阻断都生成 `dispute-rejection-receipt/v1`。对外拒件只有原因码和通用提示，不带冲突拍、相遇区间、原始时刻、实柜号或绝对员号；内部完整原因只进入本地审计账本。

### 合成演示与测试

运行完整争议测试（含两种签证法、重开持久化和 CLI 端到端）：

```bash
python3 -m unittest tests.test_dispute -v
```

运行带叙事输出的合成演示；默认写入 `/workspace/dispute-demo-state/`（已加入 `.gitignore`），也可指定临时目录：

```bash
python3 demo_dispute.py
python3 -m duty_tape.dispute_demo --root /tmp/dispute-demo
./duty-tape dispute-demo --root /tmp/dispute-demo
```

演示按要求连续验证：

| 合成条件 | 程序结果 |
|---|---|
| 甲第 1–4 拍、乙第 3–5 拍；两实柜互斥；申诉方仅看第三拍；签证齐备 | 发出只含 beat 3 的重岗通知/签函；coupon 法发出两张裁剪短联 |
| 见证岗临时缺席 | `witness_absent`，该拍候办，不写 outbox |
| 两侧门房尚未作短联 | `coupon_package_missing`；补签后两张联可逐张验签，且见证仍缺席也能寄 |
| 重新打开旧案并换入真实恢复柜表：原乙柜编号指向不互斥第三柜 C-03 | `mutex_not_established`，不发新通知；旧通知和审计事实保留 |
| 柜图回取先前互斥版，但单独撤销申诉方乙柜查看权 | `not_authorized`，即使旧签函仍在也不得按旧许可寄出 |
| 班册有安排但缺真实到岗回条 | `materials_required`，只要求补交可核验回条 |
| 另一请求方无授权 | 内部可见完整 `[3,5)` 重叠，对外拒件不含未披露时间/员号/实柜 |

演示状态包含：

```text
dispute-demo-state/
  main-case/
    synthetic-records.json       # 合成柜图、点名、回条、案件
    appeal-desk/
      dispute-state.json         # 请求方、授权、柜图、回条、案件、签函/短联/通知
      dispute-ledger.jsonl       # 哈希链审计事件
      outbox/<recipient>/*.json  # 实际写出的最小通知
  external-hall/
    cabinet-graph.json
    delivered-two-short-coupons.json
  missing-materials/
  unauthorized-party/
  demo-summary.json              # 全部断言检查结果
```

代码入口为 `duty_tape.dispute.DisputeDesk`，外部验签函数为 `check_witness_letter` 和 `check_coupon_delivery`；合成世界构造器在 `duty_tape.dispute_scenario.build_standard_world`，本次演示生成的合成输入也留存于 `examples/dispute/synthetic-records.json`，运行结果摘要在 `examples/dispute/demo-summary.json`。与磁带封条器一样，争议演示使用公开测试 HMAC 密钥，只用于可复现实验；生产部署应替换为真正的门房/见证签名设备和非对称签名。

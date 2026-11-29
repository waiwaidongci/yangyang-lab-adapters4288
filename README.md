# 校际科学教具转接头零星补货

桥北科学教具联合仓，给多所学校调拨低频使用的试验转接头。 按 SKU 逐日登记的出库需求和现存、在途、欠拨库存快照。

- 短窗口均值遇到连续零需求就会归零
- 缺报常被误当零出库；撤架日属于缺测，不能当零需求
- 有在途和欠拨时仅看货架余额会重复订货
- 闲置转接头只有留够开课周需求上界才能调给别校，留库跌破新上界要召回未结调拨单

仓管获得按提前期计算的补货点、库存位置和采购数量，以及按型号滚动回测开课周校准的需求上界、调拨单和离线领货回执。

## 模型与模块

算法为 Croston 校正预测与滚动回测。主要业务模块为 SKU 日账、预测批次、补货单、调拨单与离线领货回执。只用合成需求记录，按配置日数和历史回测估计，不建模学期突发分布。

### 撤架缺测

CSV 增加 `missing` 列：`0` 或留空表示当天在架（`demand` 必填，确认无需求填 0）；`1` 表示撤架缺测，此时 `demand` 必须留空。撤架日不喂给任何预测器、不占滚动窗口天位，也不进入回测窗口，因此不会被当成零出库。旧的六列台账仍可导入，全部按在架处理。

### 需求上界与调拨规则

- 按型号滚动回测开课周（`course_week_days`，默认 7 天）：仅保留全程在架且含正向需求的窗口，窗口触碰撤架日即丢弃。
- 每个窗口只用窗口之前的在架日拟合 Croston SBA，累计实际减预测的误差，取经验分位数（`upper_quantile`，默认 0.95，最近秩法）作为安全余量；需求上界 = 开课周预测向上取整 + 安全余量。从未观测到开课周的闲置型号上界为 0。
- 留够上界才允许开调拨单（开单即预占），负责人批准后可离线领货。
- 重新发布上界时，留库（现货减未领预占）跌破新上界的型号，其未结调拨单自动召回。
- 领货回执带实领时间（迟到记录按实领时间核销）：召回前领走照常核销；召回时刻及之后领走记待追回；未回执部分仍占调拨量。
- 待追回件签收入库只增加一次库存；回执编号（`client_ref`）重试幂等，同号内容冲突会被拒绝，重试不会重复增减库存。
- 正式导出保留原单数量，另列已核销、待追回、追回件数和未领预占。

## 启动与接口

业务入口为 FastAPI JSON 与 CSV。`/api/openapi.json` 提供接口契约，`/api/spec` 提供本项目列名、参数范围和请求示例参数。

| 服务 | 作用 | 本机映射 |
|---|---|---|
| gateway | Nginx API 反向代理 | `127.0.0.1:18465` |
| backend | FastAPI 认证、台账、运行和审计 | `127.0.0.1:19465` |
| worker | 顺序处理分析任务并提交结果 | 容器网络 |
| db | MySQL 持久化 | `127.0.0.1:17965` |
| redis | 唤醒计算 worker | 容器网络 |

`Docker Compose` 中 API 和 worker 使用同一本地 Python 3.11 镜像。数据库负责保存任务，Redis 用于唤醒，worker 同时轮询待办。演示模式启动时初始化一次，也可手工运行 `docker compose exec -T backend python -m scripts.seed_demo`。修改 JWT 密钥可在 `.env` 设置 `JWT_SECRET`。数据库演示配置和绑定均面向本机；`SEED_DEMO=false` 时不会自动创建演示账号或台账。此版本每栈运行一个 worker。

| 账号 | 权限 |
|---|---|
| `analyst@demo.local` | 导入、查看原始台账、提交分析、查看结果 |
| `admin@demo.local` | 分析员权限，以及批准或退回结果、查审计 |
| `viewer@demo.local` | 看台账摘要、获批结果及正式导出 |

三个演示账号的口令均为 `Demo-2611!`。

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:18465/api/health
```

可用下面的脚本验证三个登录，取原始 CSV 并重新导入。重复导入同名台账会返回 409。

```bash
#!/usr/bin/env bash
set -euo pipefail
base=http://127.0.0.1:18465/api
login() {
  curl -fsS "$base/auth/login" -H 'Content-Type: application/json'     --data "{\"email\":\"$1@demo.local\",\"password\":\"Demo-2611!\"}" |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}
analyst=$(login analyst)
admin=$(login admin)
viewer=$(login viewer)
curl -fsS "$base/spec"
curl -fsS "$base/datasets/demo.csv" -H "Authorization: Bearer $analyst" -o /tmp/yangyang-lab-adapters-demo.csv
python3 -c 'import json,sys; print(json.dumps({"name":"验收回导台账","csv":open(sys.argv[1],encoding="utf-8-sig").read()}))'   /tmp/yangyang-lab-adapters-demo.csv | curl -fsS "$base/datasets" -H "Authorization: Bearer $analyst"   -H 'Content-Type: application/json' --data-binary @-
```

## 一班的验收流程

1. 08:20，分析员导入 `yangyang-lab-adapters-demo.csv` 的演示副本，记录 `POST /api/datasets` 返回的 `id` 和校验值。
2. 08:25，核对 `GET /api/datasets/{id}?limit=3` 的读数和 `/api/spec` 的参数。
3. 08:30，调用 `POST /api/runs`，发送 `{"dataset_id": 2, "label": "交班试算", "settings": {}}`，替换为实际导入 ID。空设置使用项目默认参数。
4. 08:31，轮询 `GET /api/runs/{run_id}` 至 `completed` 或 `failed`，核对 `metrics`、`items`、`details`。
5. 08:40，负责人调用 `POST /api/runs/{run_id}/review`，发送 `{"decision":"approved","note":"已核对输入、计算和业务建议"}`。
6. 08:45，使用查阅账号下载 `GET /api/runs/{run_id}/export/items` 与 `/export/metrics`。写入请求和私有读取需要 `Authorization: Bearer <access_token>`。
7. 08:50，负责人在 `GET /api/audit` 核对导入、排队、执行、完成及复核状态。

状态和角色集中在 `backend/src/constants/workflow.py`，由 API schema、服务和数据表引用。项目模型在 `backend/src/domain`，依次包含数据契约、演示采样、行校验、拟合、评估、开课周上界校准和业务决策。项目首次在容器数据库运行时由 `backend/migrations/bootstrap.py` 建表。用 `docker compose down` 停止，演示验收完成后可用 `docker compose down -v --remove-orphans` 移除演示卷。

## 调拨与离线领货接口

分析员（writer）维护留存库存、发布上界、开单和登记回执；负责人（admin）复核、召回、办结和签收入库；查阅账号（viewer）只能看获批后单据与正式导出。

| 接口 | 作用 |
|---|---|
| `POST /api/transfers/stocks` / `PUT` | 初始化 / 同步某 SKU 的现货、在途、欠拨 |
| `GET /api/transfers/stocks` | 留库（现货减预占）、待追回、当前上界与可调出量 |
| `POST /api/transfers/bounds` | 按台账滚动回测开课周并发布上界，跌破即自动召回未结单 |
| `POST /api/transfers/orders` | 留够上界才开调拨单，数量即刻预占 |
| `POST /api/transfers/orders/{id}/review` | 负责人批准（可离线领货）或退回（释放预占） |
| `POST /api/transfers/orders/{id}/recall` / `close` | 手动召回 / 召回单办结未领余量 |
| `POST /api/transfers/orders/{id}/receipts` | 登记离线领货回执，按实领时间判核销或待追回，`client_ref` 幂等 |
| `POST /api/transfers/orders/{id}/recovery` | 待追回件签收入库，重试不重复增减库存 |
| `GET /api/transfers/export` | 正式 CSV：保留原单数量与追回件数 |

本地可在 `backend/` 运行 `python -m pytest` 验证域逻辑与完整调拨生命周期（使用临时 SQLite，不依赖容器）。

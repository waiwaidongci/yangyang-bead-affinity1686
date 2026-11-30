# 珠饰色卡代表色选取

小洄珠饰工作室材料档案组，管理五套供货色卡的纯后端工作流。来料工将散珠与留样并放入量测槽，逐个录入饱和强度和两组反射比例。平均色在库存里往往没有对应实珠，人工选代表有偏差，新色还会被强行贴在旧卡。向摄影和来料验收岗交接可取用的代表珠编号、留样覆盖误差和需建新色卡的珠子。

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18286/healthz
curl --fail http://127.0.0.1:18286/api/workflow
```

直接访问 API 使用端口 19286，通过网关使用 18286，PostgreSQL 映射至 17786。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `bead-supplier-card-g4.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-bead-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/bead-swatch-measurements` 定位 `bead-supplier-card-g4.csv`。自有批次通过 `POST /api/bead-swatch-measurements` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 近邻传播聚类 指标 `holdout_p90_distance`。门槛为 ≤ 0.65，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18286/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-bead-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 业务发布接口

审批通过后，`GET /api/runs/{id}/release/bead-exemplars` 发布珠饰色卡代表色选取的交接结果，主字段为 `exemplar_id`。
参数 `mode=all|routine|review` 用于筛选，`limit` 和 `offset` 用于分页。
按 `exemplar_id` 返回分组数量和复核数，可把 `group_totals` 中的键传给 `group` 取得组内分页。
响应包含原始观测批次 SHA-256，便于下游追踪。

## 摄影与来料验收色卡领用

获批分群（`exemplar_id`）可向摄影岗（`photography`）和来料验收岗（`incoming_qc`）各发一套实物色卡。两岗各领一套、互不共用：每套从每个获批色群取**训练实珠**一颗，合格口径沿用原留样误差线 `swatch_distance <= reserve_new_card_at`（留存 holdout 珠不纳入）。

1. 分析员对获批运行 `POST /api/runs/{id}/card-claims`，体 `{"station":"photography"|"incoming_qc"}`，可带 `Idempotency-Key`。并发领用按确认先后（`confirmation_seq`）分配；先发一岗后，余珠仍按同色群给另一岗配齐。同岗重试或同 key 重发回读原单，健康在岗珠不会被重新占用。
2. 来料发现坏珠时 `POST /api/runs/{id}/card-damage`，体含 `bead_id` 与说明。报损入账后仅对该单的未覆盖色群重配，健康线保持不动；某色群余珠配不齐时该线置 `short`、单据置 `stopped` 停发。
3. `GET /api/runs/{id}/card-kits` 按单回读两套色卡：逐线的代表珠与覆盖误差，以及整卡的 `mean/p90/max_swatch_distance`、缺线数和 `within_tolerance`，并附原始误差线与批次 SHA-256。

库内约束保证一颗实珠至多进入一套色卡（`card_lines_one_bead` 部分唯一索引），且只能引用合格、未报损的训练珠（可延迟约束触发器）。同一运行同岗至多一张领用单。


## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `chroma` | 0–100 |
| `red_green_ratio` | 0.1–4 |
| `blue_green_ratio` | 0.1–4 |

调优字段为 `preference_rank`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT

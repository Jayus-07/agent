# Celery 异步任务、队列与副作用统一治理规范

> 本文是跨业务异步任务标准。原有 `backend/tasks/` 中 QueueRouter、Admission、Lease/Heartbeat、Retry、Recovery、Idempotency 已有多种机制，本规范明确它们的职责分工，**不另外创建 Task Runtime 或第二张状态表**。

## 控制面与数据面

| 组件 | 源码 | 只回答的问题 |
| --- | --- | --- |
| `TaskService` | `backend/services/task_service.py` | 创建并持久化任务记录、任务状态/Lease 的数据库写读边界 |
| `TaskManager` | `backend/tasks/task_manager.py` | 已持久化任务的入队/重投、任务级暂停/取消/恢复（`pause_task`/`cancel_task`/`resume_task`）及 SSE/事件通知。注意：这是**任务级控制 API**，与「用户经 Chat/旅游/客服入口主动暂停对话运行时」不同（后者见运行时生命周期规划，尚未实现） |
| `QueueRouter` | `backend/tasks/queue_router.py` | workflow/task 到哪个逻辑 workload / 物理 queue |
| `AdmissionController` | `backend/tasks/admission/controller.py` | 容量、请求/租户并发是否可进入执行 |
| Lease / Heartbeat | `backend/tasks/lease_heartbeat.py` 与任务服务 | 当前哪个 execution 有权写任务状态（fencing；并发索引负载下通过租约原子锁防止僵尸竞争） |
| RetryPolicy | `backend/tasks/retry_policy.py` | 已知临时失败的退避和次数边界 |
| Pending Recovery | `backend/tasks/pending_recovery.py` | Worker 死亡、租约过期后能否重新领取 |
| Side Effect Ledger | `backend/tasks/side_effect.py`、`backend/shared/idempotency.py` | 外部写操作有没有实际发生、是否可安全重试 |
| Task Result Refs | `backend/tasks/result_refs.py`、`ai.task_result_refs`（迁移 122） | 大结果受控落盘与解耦：多步任务中 >8KB 的输出载荷脱离上下文落盘，仅留引用对象传递 |
| Plan Revisions | `backend/orchestration/discovery/plan_revision.py`、`ai.plan_revisions`（迁移 124） | 运行中任务的多轮自然语言计划修订（draft -> apply，基于 `base_plan_version` 乐观锁防并发覆盖） |
| Celery | `backend/tasks/celery_app.py` | broker、worker、beat 的执行和投递 |

**关键区别**：TaskService=创建/持久化；TaskManager=投递/控制；QueueRouter=去哪里；Admission=能不能进；Lease=谁能执行；Ledger=写过没有；Retry=已知可恢复错误；Recovery=进程死亡后的重新协调。不能通过 Celery `autoretry_for` 代替不确定副作用账本。

app 启动时会在 LangGraph checkpoint 初始化后调用 `TaskService.ensure_schema()`，幂等创建 `tasks`、checkpoint 辅助记录及长任务委托凭证结构；初始化通过 PostgreSQL advisory lock 串行化多进程/多实例，避免同时创建序列和表对象发生目录冲突。创建失败时 app 启动失败，不等待第一条异步任务流量触发表结构创建。版本化数据库变更仍由 `scripts/init_db.py` 和迁移台账管理；这段初始化复用现有 `backend/tasks/schema.sql`，不建立第二份任务表定义。RAG 向量表由独立 RAG 服务按其启动预热流程创建，app 不代替 RAG 服务初始化向量库。

## 生命周期与不变量

```mermaid
flowchart TD
  API[API/Workflow 发起] --> RECORD[TaskService 创建/持久化权威任务记录 + 可信主体]
  RECORD --> QUEUE[QueueRouter 登记队列]
  QUEUE --> LEASE[Worker Lease / Admission]
  LEASE -->|容量满| DEFER[受限 defer 并释放 Lease]
  DEFER --> QUEUE
  LEASE -->|允许| RUN[执行并定期 heartbeat]
  RUN --> RESULT{已知结果?}
  RESULT -->|成功| OK[持久化成功 + 释放容量]
  RESULT -->|可重试错误| RETRY[RetryPolicy 退避] --> QUEUE
  RESULT -->|不可重试| FAILED[明确失败 + 审计]
  RESULT -->|外部写未知| UNKNOWN[IN_DOUBT / 查账本]
  UNKNOWN -->|确认已写| OK
  UNKNOWN -->|确认未写且合法| RETRY
```

- **身份固定、授权动态**：队列消息与运行记录里的 actor/tenant 只证明「谁发起」，不证明「现在还有权」。执行/发布前按 actor 当前权威行复验状态、租户、角色与资源授权（`backend/security/task_authorization.py`），失权按 superseded/failed 终止，不把创建时快照当执行期授权。RAG 索引发布段已接入（`backend/app/api/routes/rag_upload.py` → `_reverify_publish_authorization`）。
- 身份、tenant、`task_id`、`execution_id`、幂等 key 互相不替代。重试/recovery/resume 保留稳定业务幂等键，`execution_id` 可更换但只证明 Lease Owner；失去 Lease 的执行者不得继续写数据。
- 任务状态以现有持久 TaskRecord/TaskStatus 为准。Redis 标志、pub/sub 与内存进度只负责控制与 UI 通知，不能代替任务正式终态。
- 取消与暂停在约定安全边界生效，不保证已执行的外部副作用自动撤销。进度 UI 必须标明 queued/running/retrying/blocked/completed/failed/unknown 的真实映射（以现有枚举为准），不能伪造完整通用枚举。
- 未登记的 workflow 默认由 QueueRouter 拒绝，只有运维明确开启受审计 fallback 才可走兼容路径。异步调度、定时 beat、手动重放都要通过该表。
- 对未知 Provider 写入、数据库提交不明、下游订单确认等不得以“超时”推定未执行；按 [幂等运维手册](../operations/idempotency-runbook.md) 查询、人工裁决或有证明地恢复。

## 新异步任务的研发顺序

首先写清：请求目标、业务 owner、资源权限、队列归属、持久化位置、时间预算、并发与容量、可重试错误列表、最多次数、外部写幂等 key、取消/恢复边界、Trace/进度、最终失败通知。然后复用已存在任务注册与消息路线；禁止把新 Celery task 写完就直接假定消费者/beat/监控自动发现。

## AT-01～AT-10 验收

| 编号 | 必须有的证据 |
| --- | --- |
| AT-01 | 未登记任务拒绝入队，登记任务路由、Worker 消费队列一致 |
| AT-02 | Admission 满额触发 bounded defer，不占用悬挂 Lease |
| AT-03 | Worker crash/Heartbeat 丢失后只能合法 Owner 接管 |
| AT-04 | 重复投递/恢复不会使账单、退款、预订等写操作重复 |
| AT-05 | 超时后写入结果未知 → 账本查询，不盲重试 |
| AT-06 | 用户/租户/服务身份在队列消息及重试中保持合法且不可伪造；执行期按 actor 复验授权，撤权后不得继续发布/写入 |
| AT-07 | 取消/暂停/恢复后前端进度与真实任务终态一致 |
| AT-08 | Redis/PG/Broker 故障不会被标为业务成功，队列错误可定位 |
| AT-09 | 索引、记忆、预算对账、客服及旅行等实际任务有各自定向回归 |
| AT-10 | Trace/告警能关联 task_id、execution_id、队列/重试，记录清洗敏感载荷 |

验证先使用隔离任务/队列及假 Provider 的副作用测试，再按风险执行真实 Worker E2E；未接本机 Docker、Redis、PG 的项保持 NOT VERIFIED。

## 全库嵌入重建任务

`tasks.rebuild_embeddings` 归属既有 `rag_index` workflow/队列；TaskRecord 使用 `biz_type=embedding_rebuild`、`biz_id=global`，这是超级管理员发起的平台级维护，不是租户自行修改全库。持久输入 `embedding_rebuild_kwargs` 保存目标模型及指纹，resume/recovery 走 `redispatch_index_task`，不另建队列或状态表。建任务或入队失败明确失败，不降级为无 TaskState 执行。

同一幂等键定位原任务，即使已有更新任务也不重复提交；同目标已有活动任务则搭车，异目标冲突。每批检查租约与配置，发布时持任务行锁及向量事务锁核对完整快照；已成功批次可在同任务恢复时复用。发布提交凭证与向量同事务写入候选命名空间的索引元数据，覆盖发布后、任务终态前进程退出的窗口。

当前重建沿用索引原子节点边界：暂停/取消在整个节点开始前或完成后生效，不保证每批立即中断，也不回滚已发布向量。配置切换后检索暂停；部分失败不会恢复 ready。阶段进度是已处理行数，不等同任务成功；只有全库校验发布及正式任务终态才能确认完成。

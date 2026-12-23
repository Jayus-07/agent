#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""init_db.py — 数据库一键初始化（建库 + 建表 + 示例数据），幂等可重跑

背景
----
项目此前有两套初始化入口，且都是「手抄迁移清单」，已经明显落后于
`backend/sql/migrations/` 里的真实迁移文件（由目录动态扫描）：

  - `docker/init-dbs.sh`：由 postgres 镜像 docker-entrypoint-initdb.d 调用，
    只在**数据卷为空的首次启动**执行一次；缺 003_agent_business / 021~024 /
    028~030。
  - `scripts/ensure_dbs.py`：给存量数据卷补齐用；缺 008~026 / 028~030 共 16 个。

结果就是新增的表/列没人落地，只能靠应用侧运行时「幂等建表」兜底，
库结构随应用版本漂移。

本脚本做的事
------------
1. 自动扫描 `backend/sql/migrations/*.sql`，按 `MIGRATION_TARGETS` 决定归属库；
   **扫到未登记的文件直接报错退出**（不静默跳过）—— 新增迁移必须登记，
   否则 CI/本地初始化会立刻告诉你，而不是悄悄漏掉。
2. 建库（不存在才建）+ 按序执行迁移 + 记录到 `public.schema_migrations`。
3. 示例数据：迁移自带的 seed（001 业务数据 / 003 记忆数据）随迁移执行，
   全部 `ON CONFLICT DO NOTHING`，重跑不会产生重复行；
   `--demo-sandbox` 额外灌客服演示数据。
4. `--check` 只体检不落库；`--force` 忽略已应用记录重跑；
   `--reset` 危险重建（需二次确认）。

表已存在时的策略（重要）
------------------------
默认 **skip：保留现有表与数据，绝不 DROP / TRUNCATE**。
单文件执行时若撞到「已存在」类错误，会自动降级为**逐语句执行**，
把该文件里还没建的对象补上（旧脚本是整个文件跳过，会漏对象）。

技术栈
------
不引入任何新框架：psycopg2 + python-dotenv（项目已在用），
连接参数复用 `backend/config/database.py` 的环境变量命名
（PGHOST/PGPORT/PGUSER/PGPASSWORD/MEMORY_PGDATABASE/BUSINESS_PGDATABASE）。

用法
----
  # 宿主机（项目 PG 在 docker 里，宿主端口 5433）
  ./.venv/Scripts/python.exe scripts/init_db.py --port 5433

  # 只体检，不落库
  ./.venv/Scripts/python.exe scripts/init_db.py --port 5433 --check

  # 容器内（compose 已注入 PGHOST=postgres PGPORT=5432）
  docker compose exec app python scripts/init_db.py

  # 追加客服演示数据
  ./.venv/Scripts/python.exe scripts/init_db.py --port 5433 --demo-sandbox

  # 危险：删库重建
  ./.venv/Scripts/python.exe scripts/init_db.py --port 5433 --reset --yes
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import time
from pathlib import Path

try:  # Windows 控制台中文兜底
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = ROOT / "backend" / "sql" / "migrations"
SEEDS_DIR = ROOT / "backend" / "sql" / "seeds"

# ── 迁移 → 目标库（单一事实源；漏登记会 fail-fast，见 main()）────────────
# business = agent_business（业务数据仓库：7 业务 schema + public 业务族）
# memory   = agent_memory（Agent 元数据 / 记忆 / 可观测 / 认证 / 客服域）
MIGRATION_TARGETS: dict[str, str] = {
    # ── agent_business ──
    "001_business_warehouse.sql": "business",
    "003_agent_business_schema.sql": "business",
    "005_schema_hardening.sql": "business",
    "007_tool_approval.sql": "business",
    "016_inventory_alerts_pg.sql": "business",
    "017_business_stores_pg.sql": "business",
    "021_selection_funnel_pg.sql": "business",
    "022_feedback_review_candidates.sql": "business",
    "106_approval_tenant_isolation.sql": "business",
    "150_retail_erp_pilot_schema.sql": "business",
    # MCP 用户确认复用 007 建立的业务库审批账本。
    "157_mcp_user_confirmation_records.sql": "business",
    # ── agent_memory ──
    "002_agent_memory_schema.sql": "memory",
    "003_agent_memory_seed.sql": "memory",
    "006_customer_service.sql": "memory",
    "008_local_auth.sql": "memory",
    "009_auth_roles.sql": "memory",
    "010_doc_registry_pg.sql": "memory",
    "011_doc_registry_version_governance.sql": "memory",
    "012_obs_trace_store_pg.sql": "memory",
    "013_obs_analytics_pg.sql": "memory",
    "014_cs_rating.sql": "memory",
    "014_rag_stores_pg.sql": "memory",
    "015_workflow_runs_pg.sql": "memory",
    "018_prompts_pg.sql": "memory",
    "019_gateway_access_logs_pg.sql": "memory",
    "020_alembic_gaps_pg.sql": "memory",
    "023_auth_sessions.sql": "memory",
    # 082 是当前本地工作区已有的旅游租户范围迁移，需在 085 旧表退役前
    # 按原定义重放；它不属于 V2 Repository 的运行时依赖。
    "082_travel_plan_tenant_scope.sql": "memory",
    # 客服确认幂等租约与 claim token；与旅行域 082 使用不同迁移名。
    "082_cs_confirmation_versioned_claim.sql": "memory",
    "024_rag_eval_fixture_set.sql": "memory",
    "025_metadata_rule_governance.sql": "memory",
    "026_metadata_shadow_jobs.sql": "memory",
    "027_rag_processing_lineage.sql": "memory",
    "028_cs_dispatch.sql": "memory",
    "029_rbac_audit.sql": "memory",
    "030_cs_dispatch_hardening.sql": "memory",
    "031_model_governance_pg.sql": "memory",
    "032_memory_embedding_vector.sql": "memory",
    "033_auth_user_lifecycle.sql": "memory",
    "034_model_runtime_governance_pg.sql": "memory",
    "035_llm_usage_cost_columns.sql": "memory",
    "036_cs_tickets.sql": "memory",
    "037_cs_qa_reports.sql": "memory",
    "038_llm_models_upstream_name.sql": "memory",
    "039_llm_models_ocr_kind.sql": "memory",
    "040_chat_sessions_summary_frontier.sql": "memory",
    "041_auth_departments.sql": "memory",
    "042_sql_query_audits.sql": "memory",
    # SQL Agent 生产收口（STOP C）：readonly 角色回收 public schema SELECT
    "043_readonly_public_revoke.sql": "business",
    # Context Budget 生产加固（STOP C 2026-09-23）：L5 摘要水位线 CAS 版本号
    "044_chat_sessions_summary_version.sql": "memory",
    # Model Governance STOP B（2026-09-23）：max_output_tokens 列 + 活跃模型
    # context_length/capabilities 登记
    "045_llm_models_governance_columns.sql": "memory",
    # Model Governance STOP C（2026-09-23）：llm_usage 身份链列 + 单价快照
    "046_llm_usage_identity_billing.sql": "memory",
    # Phase2 Step6（2026-09-24）：幂等 ledger owner_execution_id 列 + 实机探针表
    "047_side_effect_idempotency.sql": "memory",
    # Memory provenance（STOP B，2026-09-24）：memory_records origin + 溯源列。
    # 部署 unblock 登记（STOP H-D2）：该 untracked 文件在 build 上下文内导致
    # db-migrate fail-fast 挡住共享栈；与 047_side_effect 同号不同名，按
    # 文件名排序可共存。
    "047_memory_provenance.sql": "memory",
    # Memory scope + 事实版本管理（Memory STOP C，2026-09-24）：memory_records
    # tenant_id/user_key/memory_key/version 等列。Platform Readiness STOP B
    # 登记：此前未登记 + db-migrate 镜像漂移，导致「git 有 048、镜像无 048、
    # migration 静默跳过」事故复现（实库对象已被并行会话手工补齐；本登记使
    # schema_migrations 收敛，避免下次重建 rc=2 整栈拒绝启动）。
    "048_memory_scope_and_versioning.sql": "memory",
    # Memory 动态画像契约：范围/业务域、递增版本与推断待确认状态（仅元数据）。
    "088_memory_profile_scope_verification.sql": "memory",
    # L3 Celery 提取 outbox：与 user turn 同事务写入，broker 丢投由扫描器恢复。
    "089_memory_extraction_outbox.sql": "memory",
    # L2 turn 收据：同一幂等键不重复写消息或提取 outbox。
    "090_memory_turn_idempotency.sql": "memory",
    # L2 LangChain 消息：可恢复 human/ai/tool 类型及工具调用元数据。
    "091_chat_message_langchain_metadata.sql": "memory",
    # L2 会话归属：租户和用户双重隔离，旧数据仅按 auth.users 权威映射。
    "092_chat_session_tenant_scope.sql": "memory",
    # ADR-0012 第 1 期（审计 #68/#50）：记忆键加产品维度——4 表 product 列、
    # user_id 拆前缀回填、唯一键/索引全部纳入 product；抽取任务加 source_trace_id。
    "143_memory_product_scope.sql": "memory",
    # ADR-0012 第 2 期（D3）：记忆事实时间有效性——valid_from/invalid_at 两列，
    # 存量回填 valid_from=created_at；失效行不召回（is_active=False 双写），
    # 版本链可审计还原。
    "145_memory_time_validity.sql": "memory",
    # Phase3 STOP B（2026-09-24）：tasks PENDING Recovery 列 + 索引。
    # tasks 表演进权威在 backend/tasks/schema.sql（ensure_schema 幂等），
    # 本文件为 db-migrate 流程的实库执行留痕，语句全部 IF NOT EXISTS 幂等。
    # 文件当前 untracked（Phase3 会话所有）：漏登记会在下次重建触发
    # fail-fast 整栈拒绝启动，故先行登记；文件缺失的干净检出不受影响
    # （discover 按目录扫描，登记表多出条目无害）。
    "049_task_pending_recovery.sql": "memory",
    # Side-Effect 幂等人工生产验收（STOP F1，2026-09-24）：agent_actions
    # .status 枚举对齐应用契约（AgentActionRecord = simulated|executed|failed
    # 与 006 六值枚举交集仅 failed）——此前同事务审计落库在真实确认动作上
    # 必然 CheckViolation 回滚，agent_actions 生产表零落库。additive 扩枚举。
    "050_agent_actions_status_enum.sql": "memory",
    # Phase3 STOP D：confirmations 业务操作身份两列 + state CHECK 收编
    # verifying + active 语义操作 partial unique index（跨 confirmation 去重）
    "051_cs_business_operation_guard.sql": "memory",
    "052_travel_booking.sql": "memory",
    # Model Governance：补齐 031 已声明但未挂载的 model_price append-only trigger。
    "053_model_price_immutable_trigger.sql": "memory",
    # 三端账号权限最小上线改造：静态角色扩展，不引入动态角色表。
    "054_auth_super_admin.sql": "memory",
    # 企业治理 M5（2026-09-30）：llm_usage 业务归因三列（skill/tool/域），
    # 成本六维聚合补齐 Skill/Tool/Agent 维度。与 llm_usage_store_pg
    # ensure_schema 自愈段同口径。
    "055_llm_usage_attribution.sql": "memory",
    # 企业治理 M7（2026-09-30）：评测 run 台账（索引非替代，明细仍在
    # data/eval_runs 文件），prompt/模型指纹/触发者随行落库。
    "056_eval_run_records.sql": "memory",
    # 企业治理 M4（2026-09-30）：prompt 版本语义（change_kind）+ 命名指针
    # （production 与 active_version 同步 / staging 预发指向）。
    "057_prompt_alias.sql": "memory",
    # 企业治理 M9（2026-09-30）：安全事件统一表（403/JWT/Guard/Evidence
    # 四类旁路落库，writer=security/events.py 软失败）。
    "059_security_events.sql": "memory",
    # 企业治理 M10（2026-09-30）：任务操作审计表（admin retry/revoke/
    # reexecute 双写，软失败）。
    "060_task_operation_audits.sql": "memory",
    # 客服域迁移 B12（2026-09-29）：统一案件 cs_case（工单/投诉/售后收敛基座）
    "058_cs_case.sql": "memory",
    # 企业治理 M8（2026-09-30）：发布记录表（12 门 Release Gate 结果落库，
    # verify_release_gate.py 收尾直写；/releases 页消费）。编号 063：
    # 061/062 均已被并行会话 tool_contract_changes 占用（撞号连续让位）。
    "063_release_records.sql": "memory",
    # 企业治理 M13 尾项（2026-09-30）：trace_summary.ttft_ms 落库列
    # （SSE API 层收尾旁路 UPDATE，偏差记台账 D13）。
    "064_trace_summary_ttft.sql": "memory",
    # Prompt Runtime 热更新（Phase 1）：DB epoch 持久化 + Redis 失败补偿事件。
    "065_prompt_runtime_hot_reload.sql": "memory",
    # 预算治理 P0 修复（2026-10-01）：记账本位币统一 CNY（列改名 + 存量
    # ×7.20 折算，含 llm_usage 历史成本行）+ 预占 needs_review 待对账状态
    # + 滞留预占处置（legacy_stale_sweep，$6.00 带审计转队列）。
    "066_budget_cny_identity_needs_review.sql": "memory",
    # RAG 候选版本模型（2026-10-01 B 阶段）：doc_registry.active_generation
    # 发布指针 + rag_index_runs 运行记录（候选状态权威，终态一次写）。
    "067_rag_candidate_publish.sql": "memory",
    # 三端认证会话隔离（2026-10-01）：记录登录来源并按来源隔离 refresh Cookie。
    "068_auth_session_client_app.sql": "memory",
    # Prompt 发布评测门禁：记录候选发布及其评测证据。
    "069_prompt_release_records.sql": "memory",
    "071_rag_reconcile_reports.sql": "memory",
    # 企业治理验收 #9（2026-09-30）：Tool 契约变更历史台账（生成器检测到
    # 变更自动追加，GET /api/admin/tools/changes 消费）。
    "062_tool_contract_changes.sql": "memory",
    # 业务拒答未答问题登记（2026-10-03）：RAG 未命中/SQL 空结果知识缺口台账，
    # observability/unanswered.py 旁路写入，GET /api/admin/unanswered/* 消费。
    "070_unanswered_questions.sql": "memory",
    # 追问漏斗事件持久化（2026-10-03）：shown/clicked/resolved 精确累计，
    # observability/clarify_funnel.py 双写（指标=实时 rate，本表=月报真相），
    # GET /api/admin/clarify/stats 消费。
    "071_clarify_funnel_events.sql": "memory",
    # 旅游页用户决策留痕（2026-10-04 M4/G1）：草案应用/放弃、画布确认替换、
    # 档位切换、删减协商逐条落库；travel/core/decision_store.py 软失败写入，
    # GET /api/travel/decisions 消费（v1 无管理端页）。
    "072_travel_decision_audit.sql": "memory",
    # 决策留痕幂等（2026-10-04）：部分唯一索引防双击/重试重复落库。
    "073_travel_decision_idempotency.sql": "memory",
    # 评测中心（2026-10-04）：074=生命周期列/CHECK/审批一致，075=样本表 UNIQUE+RESTRICT。
    "074_eval_run_lifecycle.sql": "memory",
    "075_eval_run_samples.sql": "memory",
    "076_cs_faq_tables.sql": "memory",
    # SQL 审计补存原文（2026-10-06 拍板）：042 的 PII 保守口径被推翻。
    "077_sql_query_audits_sql_text.sql": "memory",
    # 评测 run 有效性列（2026-10-07）：VALID/INVALID_* 区分环境故障与质量失败。
    # ⚠️ 078 编号重复规范债（同 071 先例）：eval 线（main 先合）与客服线
    # （e611289）各有一个 078 文件，二者独立顺序无关，均登记。
    "078_eval_run_validity.sql": "memory",
    # 客服 handoff 状态对齐（2026-10-07 STOP CS-A P0-6）：initiated→ai_active
    # 收敛 + default 对齐 + CHECK 约束 fail-loud（幽灵状态写入层拒绝）。
    "078_cs_handoff_state_alignment.sql": "memory",
    # llm_usage Billing V2（2026-10-07 Model Billing 收口）：唯一计费事实链
    # （billing_schema_version/native/billed_cost_cny/fx/price_version 等），
    # currency='CNY' 历史行可信回填，USD/空币种行保 legacy 不猜。
    "079_llm_usage_billing_v2.sql": "memory",
    # 线上问题台账（2026-10-08 #13）：候选评测集供给侧，旁路软失败写入，
    # 管理端 data-explorer「问题收集」tab 消费（与 trace_summary 同层观测数据）。
    "080_question_ledger.sql": "memory",
    # 客服超时回访手机号（2026-10-08）：auth.users 可选 phone 字段。
    # 081 的文件先于登记合进了 main（登记在 `c97b02d fix: register user phone
    # migration` 上、未随文件一起进 main），导致 main 的 init_db.py 对
    # 「磁盘有文件但未登记」fail-fast（rc=2，RAG Smoke 的建库步骤直接红）。
    # 此处补齐登记，属修复 main 既有断链，不是本 PR 的新面。
    "081_auth_user_phone.sql": "memory",
    # 只读角色 ai 域授权收窄（2026-10-08 SQL Agent 收口）：004 的
    # `GRANT SELECT ON ALL TABLES IN SCHEMA ai` 让未纳管的
    # ai.tool_approval_requests 也进了 agent_readonly 可见面，
    # 收窄为 schema_config 声明的两张表（agent_tasks/agent_trace）。
    "083_readonly_ai_grant_scope.sql": "business",
    # 旅游助手 V2 独立行程存储、旧规划表退役与住宿/城际安排扩展。
    "084_travel_v2_schema.sql": "memory",
    "085_drop_legacy_travel_planning.sql": "memory",
    "086_travel_v2_arrangements.sql": "memory",
    # 供应商级附加请求体（2026-10-09）：llm_providers.extra_body jsonb。
    # 凭据层早已支持 extra_body（driver_compat 透传给 ChatOpenAI），但
    # 该值此前只能来自 env/代码，管理端无法配置关闭思考
    # （实测主模型 reasoning/completion=0.73，73% 生成 token 花在思考上）。
    "087_llm_provider_extra_body.sql": "memory",
    # Trip 绑定的 AI 修改原始请求指纹和操作状态，支持模型调用前幂等占位。
    "094_travel_v2_ai_edit_requests.sql": "memory",
    # AI 请求账本支持持久化冲突待确认及其终态。
    "095_travel_v2_ai_edit_pending_resolution.sql": "memory",
    # 普通 AI 改稿也先成为可恢复草案，确认后才写入 Revision。
    # （2026-12-20：原编号 160 与并行候选冲突，顺延为 162。）
    "162_travel_v2_ai_edit_pending_confirmation.sql": "memory",
    # 固定 Revision 分享与 ICS 导出。
    "096_travel_v2_revision_shares.sql": "memory",
    # 健康探测来源。
    "097_llm_model_health_probe_source.sql": "memory",
    # 同一用户跨会话的活跃退款申请按订单唯一。
    "098_cs_refund_order_unique.sql": "memory",
    "099_model_price_source_monitor.sql": "memory",
    "100_model_price_change_alert_outbox.sql": "memory",
    # Trip 创建时保存不可覆盖的原始规划会话关联。
    "101_travel_v2_trip_conversations.sql": "memory",
    # RBAC 部门创建审计，写入与 auth.departments 同库。
    "102_rbac_department_audits.sql": "memory",
    # 部门名称/状态并发修改使用乐观锁版本号。
    "103_auth_department_version.sql": "memory",
    # 部门类型、客服部门标记及部门主管关联。
    "104_rbac_department_type_manager.sql": "memory",
    "105_rag_tenant_isolation.sql": "memory",
    # RAG 知识库目录持久化、版本控制与同事务审计。
    "107_auth_knowledge_bases.sql": "memory",
    # 评测平台 V2 独立领域：版本快照、运行/逐例索引、RLS 与审计。
    "108_evaluation_v2_domain.sql": "memory",
    # 评测 Gate 人工放行意见，绑定不可变 PASS 裁决并追加留痕。
    "109_evaluation_v2_gate_approvals.sql": "memory",
    # 评测运行人工复核，绑定冻结的 Human Evaluator/Rubric 并追加校准证据。
    "110_evaluation_v2_human_reviews.sql": "memory",
    "111_evaluation_v2_case_revision_candidates.sql": "memory",
    # 非 RAG 模块的 Run 不绑定知识库语料快照。
    "112_evaluation_v2_domain_runner.sql": "memory",
    # security_events 扩展 ADMIN_ACTION：管理端主动动作（Tool 失败探针等）操作审计。
    "113_security_events_admin_action.sql": "memory",
    # MCP 能力中心：连接/凭据/工具发现与审核/快照历史/产品授权。
    "114_mcp_capability_center.sql": "memory",
    # HTTP API Tool：transport 放宽 + 工具调用定义列（Batch 1）。
    "115_http_api_tools.sql": "memory",
    # 能力包与静态能力产品授权（Batch 2）。
    "116_capability_bundles.sql": "memory",
    # 治理配置发布/回滚（Batch 5-2）。
    "117_governance_releases.sql": "memory",
    # 连接健康巡检（Batch 5-3）。
    "118_mcp_health_monitor.sql": "memory",
    # Discovery 策略与模拟器（B1）。
    "119_tool_discovery_policy.sql": "memory",
    # AI 语义契约草稿/已并入两列（决策 #19）。
    "120_tool_semantic_contract.sql": "memory",
    # AI 失败分析（决策 #20）：聚类统计 + LLM 建议落库，只建议不生效。
    "121_tool_failure_analysis.sql": "memory",
    # 任务级受控结果引用（决策 #25）：大结果 offload 落库 + 租户校验 + 24h 失效。
    "122_task_result_refs.sql": "memory",
    # 用户自动任务（决策 #27）：cron/webhook 触发 + 事件去重账本。
    "123_user_automations.sql": "memory",
    # 运行中任务的多轮计划修订（决策 #29）。
    "124_plan_revisions.sql": "memory",
    # 商城演示钱包账本（cs-workstation-v2 P2）：余额 + 流水（agent_business 库）。
    "125_mall_wallet.sql": "business",
    # 坐席工作状态 + handoff SLA 分级标记（cs-workstation-v2 P3）。
    "126_cs_agent_status_sla.sql": "memory",
    # 坐席快捷回复话术（cs-workstation-v2 P4）：个人/团队两级。
    "127_cs_canned_responses.sql": "memory",
    # 质检中心抽检评分（cs-workstation-v2 P6）：抽样/AI 预填/申诉状态机。
    "128_cs_qa_scores.sql": "memory",
    # 旅游 V2 精选模板种子（目录页/首页模板区在全新环境不再空态）。
    # 2026-11-01：原编号 125 与先行合入 main 的 125_mall_wallet 冲突，顺延为 129。
    "129_travel_v2_template_seed.sql": "memory",
    # MCP grant 租户一致性 DB 级防线（S1 审计修复）：组合外键 + 存量错配行收口。
    "130_mcp_grant_tenant_consistency.sql": "memory",
    # 用户名唯一性收窄到租户内（审计 P2）：auth.users 联合唯一 + 空租户收口。
    "131_auth_username_tenant_unique.sql": "memory",
    # 会员积分账本 + 等级档案（cs-capability-gap B2）：finance.points_ledger
    # + customer.tier_profiles（agent_business 库，余额=流水净和）。
    "132_cs_points.sql": "business",
    # 优惠券档案 + 核销记录（cs-capability-gap B3）：marketing.coupons
    # + marketing.coupon_redemptions（agent_business 库，含建 marketing schema）。
    "133_cs_coupon.sql": "business",
    # 客服支付、催办、价保、改址及发票迁移分别应用到业务库/审计库。
    "134_cs_payment.sql": "business",
    "135_cs_urge_request_action_type.sql": "memory",
    "136_cs_price_match_action_type.sql": "memory",
    "137_cs_address_change_action_type.sql": "memory",
    "138_cs_invoice_business.sql": "business",
    "139_cs_invoice_action_type.sql": "memory",
    "140_selection_funnel_tenant.sql": "business",
    "141_api_keys.sql": "memory",
    "142_cs_faq_tenant.sql": "memory",
    # 143_memory_product_scope.sql 由并行会话占用（未合入 main），本批从 144 起
    "144_budget_reservation_resolution.sql": "memory",
    "145_budget_settlement_kind.sql": "memory",
    "146_budget_resolution_audit_append_only.sql": "memory",
    # CS 能力批次新表（132/134/138）的只读误授权回收（083/043 同口径）。
    "147_readonly_revoke_cs_business_tables.sql": "business",
    # 只读角色默认授权收官（issue #440）：product/order/inventory/crawler
    # 不再自动授予新表（083 口径既定，补齐剩余四 schema）。
    "148_readonly_default_privileges_completion.sql": "business",
    # 149 预算域额度轴：三表加 domain 列（任务 9，影响预算/费用闸门；
    # 原 147/148 号连续与并行会话碰撞，改 149——145×2 先例，编号纪律同前）
    "149_budget_domain_axis.sql": "memory",
    "151_auth_sso.sql": "memory",
    "152_retire_crawler_read_access.sql": "business",
    "153_eval_case_golden.sql": "memory",
    "154_sys_config_ddl_and_price_seed.sql": "memory",
    # 旅游 V2 官方精选特色模板扩充（北京古都红墙与成都慢调漫步）
    "155_travel_v2_featured_templates.sql": "memory",
    # RAG 向量表增加 tsvector 与 GIN 倒排索引
    "156_rag_vectors_tsv_gin.sql": "memory",
    # MCP 外部连接 OAuth OBO 委托配置，沿用 114 的 memory 库归属。
    "158_mcp_oauth_on_behalf_of.sql": "memory",
    # 超时工单摘要任务持久化，确保 LLM 超时或 worker 重启后可以续跑。
    "159_cs_timeout_ticket_summary_jobs.sql": "memory",
    # 项目内 MCP OAuth 授权服务器，令牌哈希与用户会话存于 memory.auth。
    "160_mcp_local_oauth_authorization_server.sql": "memory",
    "161_agent_failed_attempt_history.sql": "memory",
}

# 数字排序之外需要压到最后执行的（依赖其它迁移先建好的对象）。
# 043/083 必须晚于 004 的 schema 级 GRANT；093 再晚于权限收口，
# 确保只读角色获得可用口令前已完成最小权限约束。
ORDER_LAST = [
    "004_readonly_role.sql",
    "043_readonly_public_revoke.sql",
    "083_readonly_ai_grant_scope.sql",
    "093_revoke_readonly_default_password.sql",
    "085_drop_legacy_travel_planning.sql",
    "086_travel_v2_arrangements.sql",
    "094_travel_v2_ai_edit_requests.sql",
    # AI 请求账本支持持久化冲突待确认及其终态。
    "095_travel_v2_ai_edit_pending_resolution.sql",
    # 固定 Revision 分享与 ICS 导出。
    "096_travel_v2_revision_shares.sql",
    # 健康探测来源。
    "097_llm_model_health_probe_source.sql",
    # Trip 创建时保存不可覆盖的原始规划会话关联。
    "101_travel_v2_trip_conversations.sql",
    # 普通 AI 改稿的确认草案复用 094 建立的请求账本。
    "162_travel_v2_ai_edit_pending_confirmation.sql",
    # 147/148/152 的 REVOKE 必须晚于 004 的 schema 级 GRANT（否则被重新授权覆盖）。
    "147_readonly_revoke_cs_business_tables.sql",
    "148_readonly_default_privileges_completion.sql",
    # ERP schema 显式 GRANT 依赖 004 创建的只读角色，并排在权限收口之后。
    "150_retail_erp_pilot_schema.sql",
    "152_retire_crawler_read_access.sql",
]
MIGRATION_TARGETS["004_readonly_role.sql"] = "business"
MIGRATION_TARGETS["093_revoke_readonly_default_password.sql"] = "business"

# 运行时管理的迁移（Platform Readiness STOP B）：对象由应用启动时的
# ensure_schema() 幂等建立，而非迁移链。fresh 库上没有这些对象，直接执行
# 会 UndefinedTable 导致整链 rc=1——统一 skip 并登记 status='skipped'，
# 实库 schema 由 ensure_schema 幂等保证（这与「登记表防 fail-fast」并不
# 冲突：登记仍在 MIGRATION_TARGETS，只是执行态为运行时托管）。
RUNTIME_MANAGED_MIGRATIONS: dict[str, str] = {
    "049_task_pending_recovery.sql":
        "tasks 表演进权威 = backend/tasks/schema.sql ensure_schema()",
}

# 可选的额外种子（--demo-sandbox）
DEMO_SANDBOX_SEED = "demo_sandbox.sql"
RETAIL_ERP_PILOT_SEED = "retail_erp_pilot.sql"

# 「已存在 / 已重复」类 SQLSTATE —— 幂等跳过，不算失败
# 42P07 重复表 | 42710 重复对象 | 42P06 重复 schema | 42P04 重复库
# 42723 重复函数 | 42P16 重复约束 | 23505 唯一键冲突（种子数据重跑）
# 42701 重复列 | 42P13? | 42883 未定义函数（扩展/版本差异，见下）
_ALREADY_EXISTS_SQLSTATES = {
    "42P07", "42710", "42P06", "42P04", "42723", "42P16", "23505", "42701",
}

_DOLLAR_RE = re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$")

_TRACK_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS public.schema_migrations (
    filename   TEXT PRIMARY KEY,
    checksum   TEXT        NOT NULL,
    status     TEXT        NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def ensure_migration_tracking_table(conn) -> None:
    """确保目标库存在迁移台账；供 init_db 与 ensure_dbs 共用。"""
    with conn.cursor() as cur:
        cur.execute(_TRACK_TABLE_SQL)
    conn.commit()


# ──────────────────────────────────────────────────────────── 环境 / 连接
def load_env_file(path: Path) -> None:
    """把 .env 读进环境（不覆盖已有变量——容器内以进程 env 为准）。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def conn_params(dbname: str, args: argparse.Namespace) -> dict:
    return {
        "host": args.host or os.getenv("PGHOST", "localhost"),
        "port": int(args.port or os.getenv("PGPORT", "5432")),
        "user": args.user or os.getenv("PGUSER", "postgres"),
        "password": os.getenv("PGPASSWORD", ""),
        "dbname": dbname,
        "connect_timeout": 8,
    }


def connect(dbname: str, args: argparse.Namespace):
    import psycopg2

    return psycopg2.connect(**conn_params(dbname, args))


# ──────────────────────────────────────────────────────────── SQL 切分
def split_sql_statements(sql: str) -> list[str]:
    """把整段 SQL 切成单条语句。

    需要处理：-- 行注释、/* */ 块注释、'单引号'（含 '' 与 E'\\n' 转义）、
    "双引号" 标识符、$$ / $tag$ 美元引用函数体。
    """
    stmts: list[str] = []
    buf: list[str] = []
    i, n = 0, len(sql)
    state = None  # None | 'line' | 'block' | 'str' | 'ident'
    dollar_tag: str | None = None

    while i < n:
        c = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        if state is None and dollar_tag is None:
            m = _DOLLAR_RE.match(sql, i)
            if m:
                dollar_tag = m.group(0)
                buf.append(dollar_tag)
                i += len(dollar_tag)
                continue
        if dollar_tag is not None:
            if sql.startswith(dollar_tag, i):
                i += len(dollar_tag)  # 先前进再置空，否则 len(None) 崩溃
                buf.append(dollar_tag)
                dollar_tag = None
                continue
            buf.append(c)
            i += 1
            continue

        if state == "line":
            buf.append(c)
            if c == "\n":
                state = None
            i += 1
            continue
        if state == "block":
            buf.append(c)
            if c == "*" and nxt == "/":
                buf.append("/")
                state = None
                i += 2
                continue
            i += 1
            continue
        if state == "str":
            buf.append(c)
            if c == "'":
                if nxt == "'":  # '' 转义
                    buf.append("'")
                    i += 2
                    continue
                state = None
            elif c == "\\":  # E'...\n...' 之类
                buf.append(nxt)
                i += 2
                continue
            i += 1
            continue
        if state == "ident":
            buf.append(c)
            if c == '"':
                state = None
            i += 1
            continue

        # ── 普通上下文 ──
        if c == "-" and nxt == "-":
            state = "line"
            buf.append(c)
            i += 1
            continue
        if c == "/" and nxt == "*":
            state = "block"
            buf.append(c)
            i += 1
            continue
        if c == "'":
            state = "str"
            buf.append(c)
            i += 1
            continue
        if c == '"':
            state = "ident"
            buf.append(c)
            i += 1
            continue
        if c == ";":
            stmt = "".join(buf).strip()
            if stmt:
                stmts.append(stmt)
            buf = []
            i += 1
            continue
        buf.append(c)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


def is_exists_error(exc: BaseException) -> bool:
    return getattr(exc, "pgcode", None) in _ALREADY_EXISTS_SQLSTATES


def checksum_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# 004 已发布版本曾包含默认口令。修改为无密码创建后，明确保留已应用旧版
# 的校验和，避免 checksum 不同导致整份授权迁移被重放。
_FROZEN_LEGACY_MIGRATION_CHECKSUMS = {
    # 历史校验和只在文件仍是已知的无密码版本时接受。
    "004_readonly_role.sql": {
        "b5c27b0ff9ff348c": "31b2b96b9b3a76ff",
    },
}
_READONLY_PASSWORD_MIGRATION = "093_revoke_readonly_default_password.sql"
_LEGACY_READONLY_USER = "agent_readonly"
_READONLY_AUTHORIZATION_MIGRATIONS = (
    "004_readonly_role.sql",
    "043_readonly_public_revoke.sql",
    "083_readonly_ai_grant_scope.sql",
    _READONLY_PASSWORD_MIGRATION,
)
_READONLY_ROLE_MARKER_PREFIX = "agent-platform:readonly-managed:"
_TERMINATE_READONLY_SESSIONS_SQL = (
    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
    "WHERE usename = %s AND pid <> pg_backend_pid()"
)


def validate_business_database_identifier(dbname: str) -> None:
    """只接受可安全写入 PostgreSQL DDL 的业务库标识符。"""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", dbname or ""):
        raise ValueError(
            "BUSINESS_PGDATABASE 不是合法 PostgreSQL 标识符 "
            "（无法安全内插 DDL）"
        )


def target_readonly_role_database(sql_text: str, dbname: str) -> str:
    """把 004 的库级授权指向配置业务库，并先校验可安全内插的标识符。"""
    validate_business_database_identifier(dbname)
    if dbname == "agent_business":
        return sql_text
    return sql_text.replace(
        "ON DATABASE agent_business",
        f'ON DATABASE "{dbname}"',
    )


def block_readonly_roles_for_migrations(
    conn,
    *,
    readonly_user: str,
) -> None:
    """在授权迁移前提交 NOLOGIN，再终止旧会话，失败时保持只读账号关闭。"""
    roles = list(dict.fromkeys((_LEGACY_READONLY_USER, readonly_user.strip())))
    _block_and_terminate_readonly_roles(conn, roles)


def _block_and_terminate_readonly_roles(conn, roles: list[str]) -> list[str]:
    """先提交 NOLOGIN 再断开会话，返回实际存在且已处理的角色。"""
    from psycopg2 import sql as pgsql

    existing_roles: list[str] = []
    for role in roles:
        if not role:
            continue
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = %s",
                (role,),
            )
            if cur.fetchone() is None:
                continue
            cur.execute(
                pgsql.SQL("ALTER ROLE {} NOLOGIN").format(
                    pgsql.Identifier(role),
                )
            )
        conn.commit()
        existing_roles.append(role)

    for role in existing_roles:
        with conn.cursor() as cur:
            cur.execute(_TERMINATE_READONLY_SESSIONS_SQL, (role,))
        conn.commit()
    return existing_roles


def _readonly_role_marker(conn) -> str:
    """按当前业务数据库生成托管标记，避免共享集群中的实例互相操作。"""
    with conn.cursor() as cur:
        cur.execute("SELECT current_database()")
        row = cur.fetchone()
    if row is None or not row[0]:
        raise RuntimeError("无法确定当前数据库，拒绝对齐只读角色")
    return f"{_READONLY_ROLE_MARKER_PREFIX}{row[0]}"


def _managed_readonly_role_names(conn) -> set[str]:
    """只读取当前业务数据库托管标记所拥有的只读角色。"""
    marker = _readonly_role_marker(conn)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT rolname FROM pg_catalog.pg_authid "
            "WHERE strpos(COALESCE("
            "pg_catalog.shobj_description(oid, 'pg_authid'), ''), %s) > 0",
            (marker,),
        )
        return {str(row[0]) for row in cur.fetchall()}


def _mark_readonly_role_managed(conn, *, role: str) -> None:
    """在角色注释中保留本数据库标记，不覆盖已有运维注释。"""
    from psycopg2 import sql as pgsql

    marker = _readonly_role_marker(conn)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pg_catalog.shobj_description(oid, 'pg_authid') "
            "FROM pg_catalog.pg_authid WHERE rolname = %s",
            (role,),
        )
        row = cur.fetchone()
        if row is None:
            return
        previous = str(row[0] or "")
        if marker in previous:
            return
        comment = "\n".join(
            part for part in (previous.rstrip(), marker) if part
        )
        cur.execute(
            pgsql.SQL("COMMENT ON ROLE {} IS {}").format(
                pgsql.Identifier(role), pgsql.Literal(comment),
            )
        )


def pending_readonly_authorization_migrations(
    conn,
    *,
    force: bool = False,
    business_db: str = "agent_business",
) -> tuple[str, ...]:
    """返回待执行的只读权限迁移；无法判断时让调用方按需安全阻断。"""
    if force:
        source_sql = (MIGRATIONS_DIR / "004_readonly_role.sql").read_text(
            encoding="utf-8",
        )
        target_readonly_role_database(source_sql, business_db)
        return _READONLY_AUTHORIZATION_MIGRATIONS

    pending: list[str] = []
    for filename in _READONLY_AUTHORIZATION_MIGRATIONS:
        sql_text = (MIGRATIONS_DIR / filename).read_text(encoding="utf-8")
        if filename == "004_readonly_role.sql":
            sql_text = target_readonly_role_database(sql_text, business_db)
        expected_checksum = checksum_of(sql_text)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT checksum, status FROM public.schema_migrations "
                "WHERE filename = %s",
                (filename,),
            )
            row = cur.fetchone()

        if row and row[1] == "applied":
            frozen_current = _FROZEN_LEGACY_MIGRATION_CHECKSUMS.get(
                filename, {},
            ).get(row[0])
            if row[0] == expected_checksum or frozen_current == expected_checksum:
                continue
        pending.append(filename)

    return tuple(pending)


# ──────────────────────────────────────────────────────────── 迁移执行
def apply_migration(
    conn,
    filename: str,
    sql: str,
    *,
    force: bool,
    readonly_password: str = "",
    readonly_user: str = _LEGACY_READONLY_USER,
) -> tuple[str, str]:
    """执行单个迁移文件，返回 (状态, 说明)。

    状态：applied（全量执行）/ applied-partial（降级逐语句补齐）/
          skipped（整文件都已是"已存在"）/ error
    """
    path_display = filename
    with conn.cursor() as cur:
        cur.execute(
            "SELECT checksum, status FROM public.schema_migrations WHERE filename = %s",
            (filename,),
        )
        row = cur.fetchone()
    if row and not force:
        frozen_current = _FROZEN_LEGACY_MIGRATION_CHECKSUMS.get(
            filename, {},
        ).get(row[0])
        if (
            row[1] == "applied"
            and frozen_current is not None
        ):
            if checksum_of(sql) == frozen_current:
                return "skipped", "已应用的历史迁移保持不变；由后续迁移完成升级"
            return "error", "冻结的历史校验和与当前文件版本不匹配，拒绝重放"
        if row[0] != checksum_of(sql):
            # 文件内容变了 → 需要重新应用（并更新 checksum）
            pass
        elif row[1] == "applied":
            return "skipped", "已应用（记录一致）"
        elif row[1] == "error":
            pass  # 上次失败，重试

    if filename == _READONLY_PASSWORD_MIGRATION:
        from psycopg2 import sql as pgsql

        try:
            target_user = str(readonly_user or _LEGACY_READONLY_USER).strip()
            if not target_user:
                raise ValueError("PG_READONLY_USER 不能为空")

            # 先提交 NOLOGIN，确保终止会话后旧口令不能在提交窗口内重连。
            # 旧默认角色始终撤销；使用自定义用户名时只给目标角色设置新口令。
            roles_to_block = list(dict.fromkeys(
                (_LEGACY_READONLY_USER, target_user),
            ))

            existing_roles: set[str] = set()
            with conn.cursor() as cur:
                for role in roles_to_block:
                    cur.execute(
                        "SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = %s",
                        (role,),
                    )
                    if cur.fetchone() is None:
                        if role == target_user and readonly_password:
                            raise RuntimeError("配置的只读角色不存在")
                        continue
                    existing_roles.add(role)
                    cur.execute(
                        pgsql.SQL("ALTER ROLE {} NOLOGIN").format(
                            pgsql.Identifier(role),
                        )
                    )
                    conn.commit()

            # NOLOGIN 已提交后再清理旧会话，阻断旧凭据重新认证的竞态窗口。
            for role in existing_roles:
                with conn.cursor() as cur:
                    cur.execute(
                        _TERMINATE_READONLY_SESSIONS_SQL,
                        (role,),
                    )
                conn.commit()

            with conn.cursor() as cur:
                if _LEGACY_READONLY_USER in existing_roles:
                    if target_user == _LEGACY_READONLY_USER and readonly_password:
                        cur.execute(
                            pgsql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                                pgsql.Identifier(target_user),
                                pgsql.Literal(readonly_password),
                            )
                        )
                    else:
                        cur.execute(
                            pgsql.SQL("ALTER ROLE {} NOLOGIN PASSWORD NULL").format(
                                pgsql.Identifier(_LEGACY_READONLY_USER),
                            )
                        )

                if target_user != _LEGACY_READONLY_USER:
                    if readonly_password:
                        cur.execute(
                            pgsql.SQL(
                                "ALTER ROLE {} WITH LOGIN PASSWORD {}"
                            ).format(
                                pgsql.Identifier(target_user),
                                pgsql.Literal(readonly_password),
                            )
                        )
                    elif target_user in existing_roles:
                        cur.execute(
                            pgsql.SQL("ALTER ROLE {} NOLOGIN PASSWORD NULL").format(
                                pgsql.Identifier(target_user),
                            )
                        )
            if target_user in existing_roles:
                _mark_readonly_role_managed(conn, role=target_user)
            _record(conn, filename, sql, "applied", commit=False)
            conn.commit()
            detail = (
                "只读角色凭据与迁移台账在阻断旧登录后提交"
                if readonly_password else "旧只读口令已撤销并阻断登录"
            )
            return "applied", detail
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            try:
                _record(conn, filename, sql, "error")
            except Exception:  # noqa: BLE001
                conn.rollback()
            return "error", f"{type(exc).__name__}: 只读凭据迁移失败"

    # ① 整文件执行（快，且保留多语句事务语义）
    with conn.cursor() as cur:
        try:
            cur.execute(sql)
            conn.commit()
            _record(conn, filename, sql, "applied")
            return "applied", "整文件执行成功"
        except Exception as e:  # noqa: BLE001
            conn.rollback()
            if not is_exists_error(e):
                _record(conn, filename, sql, "error")
                return "error", f"{type(e).__name__}: {str(e)[:200]}"
            # ② 撞到"已存在" → 降级逐语句，把缺的对象补上
            #    （旧脚本在这里直接整个文件跳过，会漏建新增对象）

    applied_new, skipped, errors = 0, 0, []
    for stmt in split_sql_statements(sql):
        with conn.cursor() as cur:
            try:
                cur.execute(stmt)
                applied_new += 1
            except Exception as e:  # noqa: BLE001
                conn.rollback()
                if is_exists_error(e):
                    skipped += 1
                else:
                    errors.append(f"{type(e).__name__}: {str(e)[:160]}")
    conn.commit()
    if errors:
        _record(conn, filename, sql, "error")
        return "error", "；".join(errors[:3])
    if applied_new == 0:
        _record(conn, filename, sql, "applied")
        return "skipped", f"全部已存在（跳过 {skipped} 条）"
    _record(conn, filename, sql, "applied")
    return "applied-partial", f"补齐 {applied_new} 条 / 跳过 {skipped} 条"


def _record(conn, filename: str, sql: str, status: str, *, commit: bool = True) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO public.schema_migrations (filename, checksum, status)
            VALUES (%s, %s, %s)
            ON CONFLICT (filename) DO UPDATE
               SET checksum = EXCLUDED.checksum,
                   status   = EXCLUDED.status,
                   applied_at = now()
            """,
            (filename, checksum_of(sql), status),
        )
    if commit:
        conn.commit()


def record_skipped_migration(conn, filename: str, sql: str) -> None:
    """按正式迁移台账记录由应用运行时负责的跳过项。"""
    _record(conn, filename, sql, "skipped")


# ──────────────────────────────────────────────────────────── 库 / 角色
def ensure_database(admin, dbname: str, *, do_create: bool) -> str:
    with admin.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,))
        exists = cur.fetchone() is not None
    if exists:
        return "已存在"
    if not do_create:
        return "缺失（--check 不创建）"
    admin.rollback()  # CREATE DATABASE 不能在事务块里跑
    admin.autocommit = True
    with admin.cursor() as cur:
        # 参数化不可用（DDL），但库名来自本文件常量/环境变量，非用户输入拼接
        cur.execute(f'CREATE DATABASE "{dbname}"')
    admin.autocommit = False
    return "已创建"


def ensure_readonly_role(conn, *, user: str, password: str) -> str:
    """持续对齐当前只读账号；取消密码或切换用户名时撤销旧登录。"""
    from psycopg2 import sql as pgsql

    target_user = str(user or _LEGACY_READONLY_USER).strip()
    if not target_user:
        raise ValueError("PG_READONLY_USER 不能为空")

    managed_roles = _managed_readonly_role_names(conn)
    roles = sorted(managed_roles | {_LEGACY_READONLY_USER, target_user})
    existing_roles: set[str] = set()
    for role in roles:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = %s",
                (role,),
            )
            if cur.fetchone() is not None:
                existing_roles.add(role)

    target_exists = target_user in existing_roles
    enabled_role = target_user if password and target_exists else None
    roles_to_disable = sorted(existing_roles - ({enabled_role} if enabled_role else set()))
    _block_and_terminate_readonly_roles(conn, roles_to_disable)

    for role in roles_to_disable:
        with conn.cursor() as cur:
            cur.execute(
                pgsql.SQL("ALTER ROLE {} NOLOGIN PASSWORD NULL").format(
                    pgsql.Identifier(role),
                )
            )
        conn.commit()

    if not target_exists:
        return f"跳过（角色 {target_user} 不存在，004 迁移应先创建）"

    if password:
        with conn.cursor() as cur:
            cur.execute(
                pgsql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                    pgsql.Identifier(target_user), pgsql.Literal(password),
                )
            )
    _mark_readonly_role_managed(conn, role=target_user)
    conn.commit()
    return "ok" if password else "已禁用只读登录（未配置 PG_READONLY_PASSWORD）"


def heal_missing_readonly_role(
    conn, *, user: str, dbname: str,
) -> str:
    """存量库恢复后自愈缺失的只读角色。

    pg_dump 备份只含库级数据，pg_roles 是集群对象不随库恢复；而
    schema_migrations 跟踪表（表数据）随库回来，004 等建角色迁移被
    幂等跳过 → 角色永远没人重建（2026-11-20 生产恢复实测：150/152
    因 role 不存在失败，部署拒绝启动）。此处探测到角色缺失时重放
    004（全幂等：IF NOT EXISTS 建角色 + 重复 GRANT 无害），跟踪表
    记录保持不变——重放后实际状态与"已应用"重新一致。
    """
    target_user = str(user or _LEGACY_READONLY_USER).strip()
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = %s", (target_user,))
        if cur.fetchone() is not None:
            return "exists"
        # 只修「跟踪表谎报 004 已应用而角色缺失」的恢复库不一致。
        # 跟踪表无 004 记录（fresh 库）时角色由迁移链正常建立，不干预：
        # 此时 004 引用的业务 schema 尚未创建，提前重放必然失败。
        cur.execute(
            "SELECT 1 FROM public.schema_migrations "
            "WHERE filename = '004_readonly_role.sql' AND status = 'applied'"
        )
        tracked = cur.fetchone() is not None
    conn.rollback()
    if not tracked:
        return "absent-but-untracked（fresh 或跟踪表未登记，由迁移链建角色）"

    sql = (MIGRATIONS_DIR / "004_readonly_role.sql").read_text(encoding="utf-8")
    sql = target_readonly_role_database(sql, dbname)
    with conn.cursor() as cur:
        cur.execute(sql)
    conn.commit()
    return "healed"


def verify_readonly(args: argparse.Namespace, dbname: str, *, user: str, password: str) -> str:
    if not password:
        return "跳过（未配置只读密码）"
    try:
        conn = connect(dbname, args)
        params = conn_params(dbname, args)
        conn.close()
        import psycopg2

        conn = psycopg2.connect(user=user, password=password, **{k: v for k, v in params.items()
                                                               if k not in ("user", "password")})
        with conn.cursor() as cur:
            cur.execute("SELECT current_user")
            who = cur.fetchone()[0]
        conn.close()
        return f"ok（{who}）"
    except Exception as e:  # noqa: BLE001
        return f"FAIL: {type(e).__name__}: {str(e)[:120]}"


def health_check(conn, dbname: str) -> str:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_schema, count(*) FROM information_schema.tables
            WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
            GROUP BY 1 ORDER BY 1
            """
        )
        rows = cur.fetchall()
    return ", ".join(f"{s}={n}" for s, n in rows) or "(空)"


def row_counts(conn, limit: int = 12) -> list[tuple[str, int]]:
    """返回数据量最多的若干张用户表，用于肉眼确认数据真的进去了。"""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT schemaname, relname, n_live_tup FROM pg_stat_user_tables
            WHERE n_live_tup > 0
            ORDER BY n_live_tup DESC LIMIT %s
            """,
            (limit,),
        )
        return [(f"{s}.{t}", int(n)) for s, t, n in cur.fetchall()]


# ──────────────────────────────────────────────────────────── 主流程
def discover_migrations() -> tuple[list[tuple[str, str]], list[str]]:
    """返回 ([(filename, target)], 未登记文件名)。"""
    files = sorted(p.name for p in MIGRATIONS_DIR.glob("*.sql"))
    ordered, unknown = [], []
    for name in files:
        target = MIGRATION_TARGETS.get(name)
        if target is None:
            unknown.append(name)
        elif name not in ORDER_LAST:
            ordered.append((name, target))
    for name in ORDER_LAST:
        if name in MIGRATION_TARGETS and (Path(MIGRATIONS_DIR / name)).exists():
            ordered.append((name, MIGRATION_TARGETS[name]))
    return ordered, unknown


def main() -> int:
    ap = argparse.ArgumentParser(
        description="数据库一键初始化（建库 + 建表 + 示例数据），幂等可重跑",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--host", help="覆盖 PGHOST（容器内为 postgres）")
    ap.add_argument("--port", help="覆盖 PGPORT（宿主机访问 docker PG 通常是 5433）")
    ap.add_argument("--user", help="覆盖 PGUSER")
    ap.add_argument("--check", action="store_true", help="只体检不落库")
    ap.add_argument("--force", action="store_true",
                    help="忽略 public.schema_migrations 记录，全部重跑（仍靠 SQL 幂等，不删数据）")
    ap.add_argument("--demo-sandbox", action="store_true",
                    help="额外灌客服演示数据 backend/sql/seeds/demo_sandbox.sql")
    ap.add_argument("--retail-erp-pilot", action="store_true",
                    help="显式灌入单店零售 ERP 合成数据（仅开发/评测库）")
    ap.add_argument("--reset", action="store_true",
                    help="危险：DROP 两个库后重建（必须配合 --yes）")
    ap.add_argument("--yes", action="store_true", help="与 --reset 配合，确认删库")
    args = ap.parse_args()

    load_env_file(ROOT / ".env")

    memory_db = os.getenv("MEMORY_PGDATABASE", "agent_memory")
    business_db = os.getenv("BUSINESS_PGDATABASE", "agent_business")
    ro_user = os.getenv("PG_READONLY_USER", "agent_readonly")
    ro_pw = os.getenv("PG_READONLY_PASSWORD", "")
    try:
        validate_business_database_identifier(business_db)
    except ValueError as exc:
        print(f"[init_db] ✗ {exc}")
        return 2
    targets = {"memory": memory_db, "business": business_db}

    plan, unknown = discover_migrations()
    print(f"[init_db] 迁移目录: {MIGRATIONS_DIR}")
    print(f"[init_db] 发现 {len(plan) + len(unknown)} 个迁移文件，"
          f"已登记 {len(plan)} 个")

    if unknown:
        print("[init_db] ✗ 以下迁移文件未登记目标库，请在 scripts/init_db.py "
              "的 MIGRATION_TARGETS 中补充后重跑：")
        for name in unknown:
            print(f"           - {name}")
        return 2

    host = args.host or os.getenv("PGHOST", "localhost")
    port = args.port or os.getenv("PGPORT", "5432")
    print(f"[init_db] 目标: {host}:{port}  memory={memory_db}  business={business_db}")

    try:
        admin = connect("postgres", args)
    except Exception as e:  # noqa: BLE001
        print(f"[init_db] ✗ 连不上 PostgreSQL: {type(e).__name__}: {e}")
        if host in ("localhost", "127.0.0.1") and port == "5432":
            print("[init_db]   提示：项目 PG 跑在 docker 里，宿主映射端口通常是 5433，"
                  "可加 --port 5433；容器内执行则无需指定。")
        return 2

    rc = 0
    try:
        with admin.cursor() as cur:
            cur.execute("SELECT version()")
            print(f"[init_db] 服务端: {cur.fetchone()[0][:50]}")

        # ── 0. 危险重建 ──
        if args.reset:
            if not args.yes:
                print("[init_db] ✗ --reset 必须配合 --yes（会删除全部数据）")
                return 2
            if args.check:
                print("[init_db] ✗ --reset 与 --check 互斥")
                return 2
            admin.rollback()  # DROP DATABASE 同样不能在事务块里跑
            admin.autocommit = True
            for db in (memory_db, business_db):
                with admin.cursor() as cur:
                    cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                                "WHERE datname = %s AND pid <> pg_backend_pid()", (db,))
                    cur.execute(f'DROP DATABASE IF EXISTS "{db}"')
                print(f"[init_db] ⚠ 已删除库: {db}")
            admin.autocommit = False

        # ── 1. 建库 ──
        for db in (memory_db, business_db):
            print(f"[init_db] 库 {db}: {ensure_database(admin, db, do_create=not args.check)}")
        admin.close()

        # ── 2. 迁移 ──
        if args.check:
            for name, target in plan:
                print(f"[init_db]   {target}/{name}: 跳过（--check）")
        else:
            for db_key, dbname in (("business", business_db), ("memory", memory_db)):
                conn = connect(dbname, args)
                ensure_migration_tracking_table(conn)

                print(f"[init_db] ── {dbname} ──")
                if db_key == "business":
                    # 恢复库可能只有表数据没有集群角色（pg_dump 不含 roles），
                    # 跟踪表谎报 004 已应用 → 幂等跳过永不重建；先探测自愈。
                    heal_status = heal_missing_readonly_role(
                        conn, user=ro_user, dbname=business_db,
                    )
                    print(f"[init_db]   只读角色探测: {heal_status}")
                    pending_readonly = pending_readonly_authorization_migrations(
                        conn,
                        force=args.force,
                        business_db=business_db,
                    )
                    if pending_readonly:
                        block_readonly_roles_for_migrations(
                            conn,
                            readonly_user=ro_user,
                        )
                    else:
                        print(
                            "[init_db]   只读权限迁移已全部应用，"
                            "跳过只读会话屏障"
                        )
                readonly_migrations_ready = True
                for name, target in plan:
                    if target != db_key:
                        continue
                    if (
                        db_key == "business"
                        and name == _READONLY_PASSWORD_MIGRATION
                        and not readonly_migrations_ready
                    ):
                        print(
                            f"[init_db]   = {name}: skipped — "
                            "前置迁移失败，保持只读角色 NOLOGIN"
                        )
                        continue
                    if name in RUNTIME_MANAGED_MIGRATIONS:
                        sql = (MIGRATIONS_DIR / name).read_text(encoding="utf-8")
                        record_skipped_migration(conn, name, sql)
                        print(f"[init_db]   = {name}: skipped — "
                              f"{RUNTIME_MANAGED_MIGRATIONS[name]}")
                        continue
                    sql = (MIGRATIONS_DIR / name).read_text(encoding="utf-8")
                    if db_key == "business" and name == "004_readonly_role.sql":
                        sql = target_readonly_role_database(sql, business_db)
                    t0 = time.time()
                    status, detail = apply_migration(
                        conn,
                        name,
                        sql,
                        force=args.force,
                        readonly_password=ro_pw,
                        readonly_user=ro_user,
                    )
                    mark = {"applied": "✓", "applied-partial": "~",
                            "skipped": "=", "error": "✗"}[status]
                    print(f"[init_db]   {mark} {name}: {status} — {detail} "
                          f"({time.time() - t0:.1f}s)")
                    if status == "error":
                        rc = 1
                        if db_key == "business":
                            readonly_migrations_ready = False

                if db_key == "business":
                    if readonly_migrations_ready:
                        print(
                            f"[init_db]   只读角色密码对齐: "
                            f"{ensure_readonly_role(conn, user=ro_user, password=ro_pw)}"
                        )
                    else:
                        print(
                            "[init_db]   只读角色保持 NOLOGIN："
                            "前置迁移未全部成功"
                        )

                if args.demo_sandbox and db_key == "business":
                    seed_path = SEEDS_DIR / DEMO_SANDBOX_SEED
                    if seed_path.exists():
                        sql = seed_path.read_text(encoding="utf-8")
                        status, detail = apply_migration(
                            conn, f"seed:{DEMO_SANDBOX_SEED}", sql, force=True
                        )
                        print(f"[init_db]   ✓ 演示数据 {DEMO_SANDBOX_SEED}: {status} — {detail}")
                    else:
                        print(f"[init_db]   ✗ 演示数据文件不存在: {seed_path}")
                        rc = 1

                if args.retail_erp_pilot and db_key == "business":
                    seed_path = SEEDS_DIR / RETAIL_ERP_PILOT_SEED
                    if not readonly_migrations_ready:
                        print(
                            "[init_db]   ✗ ERP 合成数据未导入：业务库前置迁移失败"
                        )
                        rc = 1
                    elif not seed_path.exists():
                        print(f"[init_db]   ✗ ERP 合成数据文件不存在: {seed_path}")
                        rc = 1
                    else:
                        sql = seed_path.read_text(encoding="utf-8")
                        status, detail = apply_migration(
                            conn, f"seed:{RETAIL_ERP_PILOT_SEED}", sql, force=True
                        )
                        print(
                            f"[init_db]   ✓ ERP 合成数据 {RETAIL_ERP_PILOT_SEED}: "
                            f"{status} — {detail}"
                        )
                        if status == "error":
                            rc = 1

                print(f"[init_db]   {dbname} 表分布: {health_check(conn, dbname)}")
                top = row_counts(conn)
                if top:
                    print("[init_db]   数据量 Top: " +
                          ", ".join(f"{t}={n}" for t, n in top[:8]))
                conn.close()

        # ── 3. 只读账号实测 ──
        if not args.check:
            print(f"[init_db] 只读账号连通性: "
                  f"{verify_readonly(args, business_db, user=ro_user, password=ro_pw)}")
    finally:
        try:
            admin.close()
        except Exception:  # noqa: BLE001
            pass

    print(f"[init_db] 完成 rc={rc}")
    return rc


if __name__ == "__main__":
    sys.exit(main())

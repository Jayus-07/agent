"""app/api/router.py — 路由聚合

集中注册所有 API 路由，避免 server.py 直接 import 每个 router。
新增路由时只需在此处添加一行 include_router。
"""
from fastapi import APIRouter

from backend.app.api.routes import (
    admin_email,
    admin_tasks,
    admin_travel_services,
    admin_bundles,
    admin_mcp,
    admin_tools,
    admin_governance_releases,
    admin_releases,
    admin_security,
    admin_unanswered,
    admin_clarify,
    agents,
    agent_roundtable,
    agent_chat_tasks,
    approvals,
    auth_local,
    auth_sso,
    automations,
    capabilities,
    chat,
    consistency,
    cs_admin,
    cs_agent_offers,
    cs_agent_ws,
    cs_canned,
    cs_dashboard,
    cs_inventory,
    cs_knowledge,
    cs_qa,
    cs_refund_review,
    cs_dispatch,
    cs_customer,
    cs_ops,
    data,
    demo,
    evaluation,
    evaluation_datasets,
    evaluation_v2,
    feedback,
    internal_ai,
    inventory_alerts,
    llm,
    mall,
    maps,
    mcp,
    mcp_oauth,
    memory,
    observability,
    prompts,
    prompt_releases,
    question_ledger,
    prompt_eval_callback,
    plan_revisions,
    rag,
    rbac,
    report,
    report_files,
    reports,
    schedules,
    budgets,
    cs_tickets,
    idempotency,
    model_config,
    model_prices,
    sql,
    sys_config_admin,
    sys_model_roles,
    sys_providers,
    tasks,
    travel,
    travel_inventory,
    workflows,
)
from backend.app.api.routes.health import router as health_router
from backend.app.api.routes.keyword_routes import router as keyword_router
from backend.travel_v2.api.router import router as travel_v2_router

api_router = APIRouter()

# ── 业务路由 ──────────────────────────────────
api_router.include_router(auth_local.router)  # 自建认证（2026-09-15 拆分，替代 Java auth-service）
api_router.include_router(auth_local.sys_router)  # 用户中心（register）
api_router.include_router(mcp_oauth.metadata_router)  # OAuth AS 元数据发现（RFC 8414）
api_router.include_router(mcp_oauth.router)  # MCP OAuth 授权码、令牌与 introspection
api_router.include_router(auth_sso.public_router)  # 外部身份确认 + 本地会话签发
api_router.include_router(auth_sso.admin_router)  # 本地管理员配置和身份显式绑定
api_router.include_router(rbac.router)  # 管理端 RBAC、客服档案与会话撤销
api_router.include_router(sys_config_admin.router)  # 灰度开关动态配置（2026-09-16 Lite，管理员闸）
api_router.include_router(sys_providers.router)  # 模型供应商清单与分级探测
api_router.include_router(sys_model_roles.router)  # 模型角色生效视图
api_router.include_router(sys_model_roles._health_router)  # 模型健康缓存 + 手动探测（治理 2026-09-22）
api_router.include_router(model_config.router)  # 模型配置写入、历史与漂移
api_router.include_router(chat.router)
api_router.include_router(sql.router)
api_router.include_router(rag.router)
api_router.include_router(keyword_router)
api_router.include_router(report.router)
api_router.include_router(llm.router)
api_router.include_router(observability.router)
api_router.include_router(memory.router)
api_router.include_router(data.router)
api_router.include_router(data.assets_router)
api_router.include_router(data.pipeline_router)
api_router.include_router(mcp.router)
api_router.include_router(agents.router)  # Agent 层只读总览（B13 管理端 /agents）
api_router.include_router(agent_roundtable.router)  # Agent 圆桌演示（管理端 /agents/roundtable；SSE+LLM 消耗，独立于 agents 只读承诺）
api_router.include_router(capabilities.router)  # Capability 清单只读对账（B13 管理端 /skills）
api_router.include_router(consistency.router)  # 资产一致性单页对账矩阵（治理 M6）
api_router.include_router(admin_tools.router)
api_router.include_router(admin_mcp.router)  # MCP 能力中心（连接/发现/审核/授权/测试）  # Tool 治理统计与清单（治理 M2）
api_router.include_router(admin_travel_services.router)  # 商旅与文旅扩展服务管理（小红书/高德/天气/12306）
api_router.include_router(admin_bundles.router)  # 能力包与产品授权矩阵（Batch 2）
api_router.include_router(admin_governance_releases.router)  # 治理配置发布/回滚/导入（Batch 5-2）
api_router.include_router(admin_email.router)  # 邮件通道状态（审批中心通道卡片）
api_router.include_router(admin_security.router)  # 安全事件查询（治理 M9）
api_router.include_router(admin_unanswered.router)  # 未答问题查询（知识运营闭环）
api_router.include_router(admin_clarify.router)  # 追问漏斗双口径聚合（live rate + PG 精确）
api_router.include_router(admin_releases.router)  # 发布记录查询（治理 M8）
api_router.include_router(workflows.router)
api_router.include_router(inventory_alerts.router)
api_router.include_router(demo.router)
api_router.include_router(reports.router)
api_router.include_router(schedules.router)
api_router.include_router(automations.router)  # 用户自动任务 CRUD（决策 #27）
api_router.include_router(automations.webhook_router)  # Webhook 回调入口（验签/去重/租户绑定）
api_router.include_router(automations.admin_router)  # 管理端自动任务总览与开关
api_router.include_router(plan_revisions.router)  # 运行中任务多轮计划修订（决策 #29）
api_router.include_router(feedback.router)  # 2026-08-11 P1 反馈循环
api_router.include_router(prompts.router)  # Prompt 管理
api_router.include_router(prompts.admin_runtime_router)  # Prompt Runtime 状态
api_router.include_router(cs_admin.router)  # 客服会话管理
api_router.include_router(cs_admin.confirm_router)  # P3.1: 确认卡片端点
api_router.include_router(cs_dispatch.router)  # P4: 用户直接请求人工入池
api_router.include_router(cs_customer.router)  # 用户客服页当前用户档案与近期订单
api_router.include_router(mall.router)  # cs-workstation-v2 P2: 商城演示域（商品/钱包/订单）
api_router.include_router(cs_agent_offers.router)  # P7: 坐席 offer 接单/拒单/主管重派
api_router.include_router(cs_canned.router)  # cs-workstation-v2 P4: 快捷回复话术（个人/团队）
api_router.include_router(cs_refund_review.router)  # cs-workstation-v2 P5: 退款审核（supervisor）
api_router.include_router(cs_qa.router)  # cs-workstation-v2 P6: 质检中心（抽检/评分/申诉/日报）
api_router.include_router(cs_dashboard.router)  # cs-workstation-v2 P7: 数据看板（六卡/趋势/意图/绩效）
api_router.include_router(cs_inventory.router)  # capability-governance G4: 客服意图目录（supervisor 运营只读）
api_router.include_router(cs_knowledge.router)  # cs-workstation-v2 P7: 知识助手（未解决/FAQ 草稿/检索）
api_router.include_router(cs_ops.router)  # P8: 派单运营统计（admin）
api_router.include_router(cs_tickets.router)  # 批次C: 统一工单（用户查询 + supervisor 流转）
api_router.include_router(cs_agent_ws.router)  # 坐席 WS 实时推送（ticket 鉴权，不走 X-API-Key）
api_router.include_router(evaluation.router)  # 评测集管理
api_router.include_router(evaluation_datasets.router)  # 评测集治理与候选审核
api_router.include_router(evaluation_v2.router)  # 评测平台 V2 独立领域
api_router.include_router(prompt_releases.router)  # Prompt 发布评测门禁
api_router.include_router(prompt_eval_callback.router)  # 外部 Prompt 评测回调
api_router.include_router(internal_ai.router)  # Java→Python 工具网关（X-Internal-Token 鉴权）
api_router.include_router(approvals.router)  # 写操作工具审批门（human-in-the-loop）
api_router.include_router(budgets.router)  # 用户预算与管理员预算治理
api_router.include_router(model_prices.router)  # 模型价格版本与双人审核治理
api_router.include_router(idempotency.router)  # 原操作者幂等状态查询
api_router.include_router(tasks.router)  # 异步任务编排（Celery + LangGraph checkpoint）
api_router.include_router(agent_chat_tasks.router)
api_router.include_router(admin_tasks.router)  # 管理端任务中心（管理员闸 + 操作审计）
api_router.include_router(maps.router)  # 腾讯位置服务代理（前端调 /api/map/*，Key 不出后端）
api_router.include_router(travel.router)  # 旅游域 REST：plan/ICS导出/反馈/偏好/推荐（2026-09-22）
api_router.include_router(travel_inventory.router)  # capability-governance G5: 旅游域意图目录（静态清单+统计降级标注）
api_router.include_router(travel_v2_router)  # 旅游 V2：独立 Trip/Revision/Template 数据接口
api_router.include_router(question_ledger.router)  # 线上问题台账（候选评测集供给侧，2026-10-08 #13）
api_router.include_router(report_files.router)  # 报告图表 artifact 只读服务（图表落盘改造配套）

# ── 系统路由 ──────────────────────────────────
api_router.include_router(health_router)


__all__ = ["api_router"]

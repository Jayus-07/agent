"""tasks/celery_app.py — Celery 应用工厂。

设计原则：
- Redis 同时作 broker 与 result backend（与业务缓存分库，默认 /1）
- 全部配置来自环境变量（backend.config.tasks），无硬编码
- 只调度不承载 Agent 状态：任务 payload 仅 task_id（json 可序列化）
- acks_late + prefetch=1：Worker 宕机任务自动回队；多实例公平消费
"""
import os

from celery import Celery
from celery.schedules import crontab
from celery.signals import worker_process_init

from backend.config.tasks import (
    CELERY_AGENT_QUEUE,
    CELERY_BROKER_URL,
    CELERY_BROKER_VISIBILITY_TIMEOUT,
    CELERY_HARD_TASK_TIMEOUT,
    CELERY_RESULT_BACKEND,
    CELERY_TASK_TIMEOUT,
    TASK_PENDING_RECOVERY_SCAN_INTERVAL_SECONDS,
    TASK_RECOVERY_SWEEP_INTERVAL,
    TASK_ZOMBIE_RECONCILE_INTERVAL,
)
from backend.shared.logger import logger
from backend.tasks.queue_router import beat_queue, celery_task_routes

celery_app = Celery(
    "agent_tasks",
    broker=CELERY_BROKER_URL,
    backend=CELERY_RESULT_BACKEND,
    include=["backend.tasks.agent_tasks",     # Worker 启动自动注册任务模块
             "backend.tasks.index_tasks",     # 阶段4：RAG 上传索引队列化任务
             "backend.tasks.rag_maintenance_tasks",  # 索引只读对账
             "backend.tasks.cs_maintenance_tasks",  # P2.4：客服全局维护（beat）
             "backend.tasks.cs_qa_tasks",  # 批次D：客服质检每日报表（beat）
             "backend.tasks.task_maintenance_tasks",  # B5：僵尸任务 reconcile（beat）
             "backend.tasks.side_effect_probe_tasks",  # Step6：副作用幂等实机探针（env 门禁）
             "backend.tasks.model_health_tasks",  # 治理：模型健康周期探测（beat）
             "backend.tasks.model_price_monitor_tasks",  # 公开模型价格页每日巡检
             "backend.tasks.budget_reconciliation_tasks",  # 治理：预算对账日报（beat）
             "backend.tasks.memory_maintenance_tasks",  # STOP C：Memory 衰减生命周期（beat）
             "backend.tasks.memory_extraction_tasks",  # L3 durable outbox + 提取 worker
             "backend.tasks.travel_booking_tasks",  # STOP L：Booking 恢复扫描（beat）
             "backend.tasks.prompt_eval_tasks",  # Prompt 发布评测 GitHub 轮询
             "backend.tasks.eval_sampling_tasks",  # eval-closure B3：在线采样评测每日调度
             "backend.tasks.automation_tasks",  # 决策#27：用户自动任务（cron 扫描/触发/清理）
             "backend.tasks.signals",         # 运行时埋点（worker/queue/耗时/异常）
             "backend.observability.worker_metrics"],  # Phase2-F：worker 指标端点
)

celery_app.conf.update(
    # ── 序列化：payload 仅 task_id，json 足够（禁 pickle，安全 + 跨语言）──
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],

    # ── 可靠性 ──
    task_acks_late=True,                 # 执行完才 ack：Worker 宕机任务回队重投
    worker_prefetch_multiplier=1,        # 长任务公平分发，防止单实例饿死队列
    task_reject_on_worker_lost=True,     # Worker 被 OOM kill 等异常退出 → 任务回队
    # Phase2 Step1：visibility_timeout 显式化（原 kombu/Redis 默认 3600s）。
    # 定位 = Runtime 恢复（stale sweeper ~3min）之后的 broker 第二层兜底；
    # 取值必须 > 单条消息未 ack 时长上界（hard limit 1830s）+ 余量，
    # 推导见 backend/config/tasks.py 与 Step1 报告，禁止为恢复速度压小。
    broker_transport_options={
        "visibility_timeout": CELERY_BROKER_VISIBILITY_TIMEOUT,
    },
    broker_connection_retry_on_startup=True,
    task_track_started=True,             # STARTED 状态可见（监控用）
    # 事件流（celery-exporter 消费：celery_task_{sent,succeeded,failed,retried}_total）
    worker_send_task_events=True,
    task_send_sent_event=True,

    # ── 超时 ──
    task_soft_time_limit=CELERY_TASK_TIMEOUT,   # 触发 SoftTimeLimitExceeded → FAILED
    task_time_limit=CELERY_HARD_TASK_TIMEOUT,   # 硬杀兜底

    # ── 结果 ──
    result_expires=86400,                # result backend 24h 过期（状态权威在 PG）
    timezone="Asia/Shanghai",
    enable_utc=True,

    # ── 路由（Phase2 Step3 收口）────────────────────────────
    # task_routes / beat 的队列映射一律从 tasks.queue_router（唯一事实源）
    # 派生，本文件不得手写第二份 workflow→queue 表（G2）。
    # default queue 仅兜底未登记 task name——正常路径全部显式路由。
    task_default_queue=CELERY_AGENT_QUEUE,
    task_routes=celery_task_routes(),

    # ── Beat 周期任务（P2.4：客服全局维护，60s 兜底扫描）──
    # 幂等（原子条件 UPDATE）：重复调度/多实例并发安全，无需去重键
    # Step3：每项显式 options.queue（经 QueueRouter beat_queue 解析），
    # 不再依赖 task_default_queue 隐式决定；maintenance/report 当前
    # 物理共享 agent worker（Step5 待拆，logical 口径见 queue_router）。
    beat_schedule={
        # eval-closure B3（2026-11-04）：在线流量采样评测。每日 09:30
        # Asia/Shanghai（01:30 UTC；Celery app timezone=Asia/Shanghai）
        # 抽近期 trace（优先负反馈/失败/降级）judge 打分后落 eval_run_records
        # （trigger=online）。开关 EVAL_ONLINE_SAMPLER_ENABLED 默认关——
        # 关闭时任务返回 skipped 正常结束；重跑按 run_id 幂等覆盖。
        "eval-online-sampling": {
            "task": "evaluation.online_sampling",
            "schedule": crontab(hour=9, minute=30),
            "options": {"queue": beat_queue("evaluation.online_sampling")},
        },
        "rag-index-reconcile": {
            "task": "rag.index_reconcile",
            "schedule": crontab(hour=2, minute=0),  # 应用 timezone=Asia/Shanghai
            "options": {"queue": beat_queue("rag.index_reconcile")},
        },
        "rag-parsing-timeout-watchdog": {
            "task": "rag.parsing_timeout_watchdog",
            "schedule": 900.0,
            "options": {"queue": beat_queue("rag.parsing_timeout_watchdog")},
        },
        "cs-handoff-timeout-scan": {
            "task": "cs.handoff_timeout_scan",
            "schedule": 60.0,
            "options": {"queue": beat_queue("cs.handoff_timeout_scan")},
        },
        "cs-confirmation-expiry-scan": {
            "task": "cs.confirmation_expiry_scan",
            "schedule": 60.0,
            "options": {"queue": beat_queue("cs.confirmation_expiry_scan")},
        },
        "cs-event-outbox-compensation": {
            "task": "cs.event_outbox_compensation",
            "schedule": 15.0,
            "options": {"queue": beat_queue("cs.event_outbox_compensation")},
        },
        # STOP L：Booking 恢复扫描（确认过期兜底 + stale SUBMITTING/IN_DOUBT
        # 按能力对账/重放；全部动作经状态机与幂等账本白名单，重复执行无害）
        "travel-booking-recovery": {
            "task": "travel.booking_recovery_scan",
            "schedule": 60.0,
            "options": {"queue": beat_queue("travel.booking_recovery_scan")},
        },
        # 批次D（2026-09-22）：客服质检每日报表。每日 06:10 UTC 聚合昨日
        # 指标（幂等覆盖 qa_daily_reports）；失败自动重试（最多 3 次）。
        "cs-qa-daily-report": {
            "task": "cs.qa_daily_report",
            "schedule": crontab(hour=6, minute=10),
            "options": {"queue": beat_queue("cs.qa_daily_report")},
        },
        # cs-workstation-v2 P6：质检每日抽样。06:05 UTC（先于 06:10 日报，
        # 保证日报 qa_sampling 段聚合到本批次）；昨日已关闭会话 →
        # cs_qa_scores，UNIQUE 去重重跑幂等，抽样量 CS_QA_SAMPLE_SIZE。
        "cs-qa-daily-sampling": {
            "task": "cs.qa_daily_sampling",
            "schedule": crontab(hour=6, minute=5),
            "options": {"queue": beat_queue("cs.qa_daily_sampling")},
        },
        # A8a（2026-10-05）：FAQ 缺口周检。每周一 06:25 UTC（日报后）
        # 只读清单 + JSON 归档（缺口闭环台账输入，C6/A8 验收）。
        "cs-faq-gap-review": {
            "task": "cs.faq.gap_review",
            "schedule": crontab(day_of_week=1, hour=6, minute=25),
            "options": {"queue": beat_queue("cs.faq.gap_review")},
        },
        # STOP C（2026-09-24）：Memory 衰减生命周期。每日 04:30 UTC 衰减
        # 久未访问的 inferred/legacy 记忆（第 2 期 D4 对齐：仅降权不归档）；
        # explicit 豁免（用户显式记忆不因时间消失）。幂等条件 UPDATE，
        # 失败自动重试。
        "memory-daily-decay": {
            "task": "memory.daily_decay",
            "schedule": crontab(hour=4, minute=30),
            "options": {"queue": beat_queue("memory.daily_decay")},
        },
        # ADR-0012 第 2 期（D4）：dreaming 整合。每日 03:30 UTC（decay 前）
        # unkeyed 碎片合并/矛盾失效，动作走 supersede 版本链可回滚；
        # MEMORY_DREAMING_ENABLED 默认关，关闭时空跑返回 skipped。
        "memory-dreaming": {
            "task": "memory.dreaming",
            "schedule": crontab(hour=3, minute=30),
            "options": {"queue": beat_queue("memory.dreaming")},
        },
        "memory-extraction-recovery": {
            "task": "memory.extraction_recovery",
            "schedule": 15.0,
            "options": {"queue": beat_queue("memory.extraction_recovery")},
        },
        # B5（2026-09-21 高并发审查）：僵尸任务定期收尸。
        # 阈值与间隔均可经 env 覆盖（TASK_ZOMBIE_*，见 backend/config/tasks.py）
        "tasks-zombie-reconcile": {
            "task": "tasks.zombie_reconcile",
            "schedule": float(TASK_ZOMBIE_RECONCILE_INTERVAL),
            "options": {"queue": beat_queue("tasks.zombie_reconcile")},
        },
        # Phase2 Step1：stale execution 自动恢复主路径。租约过期的 RUNNING
        # 任务由本任务原子认领并经 QueueRouter 重投（不等 visibility_timeout、
        # 无需 admin retry）；zombie reconcile 退化为最终兜底。
        "tasks-stale-execution-recovery": {
            "task": "tasks.stale_execution_recovery",
            "schedule": float(TASK_RECOVERY_SWEEP_INTERVAL),
            "options": {"queue": beat_queue("tasks.stale_execution_recovery")},
        },
        # Phase3 STOP B：PENDING recovery accelerator。派发丢失的 stale
        # PENDING（publish 失败孤儿 / broker 消息丢失 / unacked 死等）主动
        # CAS 认领并经 QueueRouter 重投；intentional defer 由
        # dispatch_not_before_at durable 排除；visibility_timeout 仍为最终兜底。
        "tasks-pending-recovery": {
            "task": "tasks.pending_recovery",
            "schedule": float(TASK_PENDING_RECOVERY_SCAN_INTERVAL_SECONDS),
            "options": {"queue": beat_queue("tasks.pending_recovery")},
        },
        # Phase2 Step6：幂等 ledger 保留策略。只清显式 TTL 已过期的记录，
        # 业务动作类默认无 expires_at（永久保留）→ 本任务常态空跑兜底。
        "tasks-idempotency-retention": {
            "task": "tasks.idempotency_retention",
            "schedule": crontab(hour=3, minute=30),
            "options": {"queue": beat_queue("tasks.idempotency_retention")},
        },
        # 任务 JWT 最长 30 分钟有效；终态触发器即时清理，其余过期密文
        # 每 5 分钟由 maintenance worker 物理删除，避免长期残留。
        "tasks-delegated-credential-cleanup": {
            "task": "tasks.delegated_credential_cleanup",
            "schedule": 300.0,
            "options": {"queue": beat_queue("tasks.delegated_credential_cleanup")},
        },
        # 治理改造（2026-09-22）：模型健康周期探测 → llm_model_health 缓存。
        # 页面只读缓存；间隔经 env MODEL_HEALTH_SCAN_INTERVAL 可调（默认 300s）。
        "model-health-scan": {
            "task": "model.health_scan",
            "schedule": float(os.getenv("MODEL_HEALTH_SCAN_INTERVAL", "300")),
            "options": {"queue": beat_queue("model.health_scan")},
        },
        # 对账日报（2026-10-02）：每日 UTC 21:15（北京 05:15）聚合窗口
        # 未决率与估算结算占比，超阈值出告警。幂等只读聚合 + 告警冷却。
        "budget-reconciliation-check": {
            "task": "budget.reconciliation_check",
            "schedule": crontab(hour=21, minute=15),
            "options": {"queue": beat_queue("budget.reconciliation_check")},
        },
        # 每日 08:00 北京时间读取公开价格页；只记录和告警，不更新计费价。
        "model-price-page-monitor": {
            "task": "model.price_page_monitor",
            "schedule": crontab(hour=8, minute=0),
            "options": {"queue": beat_queue("model.price_page_monitor")},
        },
        # 决策 #27（2026-10-28）：用户自动任务 cron 到期扫描。每分钟扫描
        # enabled cron 自动任务，窗口命中经原子认领（last_run_at 条件 UPDATE
        # + 事件唯一索引双保险）后派 automations.run 复用既有执行链。
        # beat 单实例纪律：调度只在本进程发生，worker 多副本安全。
        "automations-cron-scan": {
            "task": "automations.scan",
            "schedule": 60.0,
            "options": {"queue": beat_queue("automations.scan")},
        },
        # #25 尾巴：每日 03:45 UTC 清理过期任务结果引用（result_refs 24h
        # 失效）。result_refs 模块随 #123 PR 交付，未合并期间本任务显式
        # 失败（惰性导入 + 不吞异常），合并后自动恢复。
        "automations-cleanup-result-refs": {
            "task": "automations.cleanup_result_refs",
            "schedule": crontab(hour=3, minute=45),
            "options": {"queue": beat_queue("automations.cleanup_result_refs")},
        },
    },
)


def refresh_worker_model_registry() -> bool:
    """在 Worker 进程内加载数据库模型覆盖层。

    app 和 rag-service 的启动流程会主动刷新注册表，但 Celery prefork
    子进程有独立的 Python 内存。若不在这里刷新，索引任务会退回空的
    env/code-default 配置，进而把管理端已经保存的 OCR/Embedding 误判为未配置。
    """
    try:
        from backend.infra.async_utils import run_on_worker_loop
        from backend.infra.llm.registry_store import refresh_registry

        loaded = bool(run_on_worker_loop(refresh_registry()))
        if not loaded:
            logger.warning("[Worker] 模型注册表未加载，保留现有进程内配置")
        return loaded
    except Exception:
        logger.warning("[Worker] 模型注册表刷新失败，任务将使用上次已知配置", exc_info=True)
        return False


def refresh_worker_prompt_snapshot() -> bool:
    """worker 子进程加载 Prompt DB 快照（STOP B，2026-09-28）。

    索引管线跑在 worker 进程里，metadata_extract 走 render_sync（同步、
    只读进程内 snapshot、不查 DB）——不刷新的话永远落到内置 defaults，
    DB 发布的版本对 worker 不生效（prompt_fallback=true）。fresh fork
    子进程无运行中的 event loop，asyncio.run 安全（与模型注册表刷新同款）；
    失败回退 defaults 并由 metadata_llm 侧显式告警，不阻塞 worker 启动。
    """
    try:
        from backend.infra.async_utils import run_on_worker_loop
        from backend.prompts.service import prompt_service

        run_on_worker_loop(prompt_service.refresh_snapshot())
        logger.info("[Worker] Prompt DB 快照加载完成")
        return True
    except Exception:
        logger.warning("[Worker] Prompt DB 快照加载失败，索引期提示词回退 defaults", exc_info=True)
        return False


@worker_process_init.connect(weak=False)
def _on_worker_process_init(**_kwargs) -> None:
    """prefork 子进程启动时建立自己的模型配置快照。"""
    refresh_worker_model_registry()
    refresh_worker_prompt_snapshot()
    try:
        from backend.prompts.hot_reload import start_prompt_reload_listener

        start_prompt_reload_listener()
    except Exception:
        logger.warning("[Worker] PromptHotReload listener 启动失败", exc_info=True)

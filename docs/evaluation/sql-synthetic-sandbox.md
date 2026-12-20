# SQL 评测合成库

V2 的 SQL 有两种方式，必须在运行记录中区分：

- `offline`：只检查题目、标准 SQL 和安全契约，不连接数据库，也不调用模型。
- `sql_readonly`：调用 SQL 生成器，并在固定的本机合成库上只读执行；答案 SQL 和模型生成 SQL 都查同一个目标。

实跑目标只有 `local-synthetic-sql-v1`，固定指向 `agent_eval_sql_sandbox` / `agent_eval_sql_reader`。题集必须只使用这个沙箱存在的结构；当前初始化器只建 `product.products` 和 3 条合成商品，不能拿它测其他业务表。

## 初始化器

默认只预览，不读取口令、不连接 PostgreSQL：

```powershell
python -m backend.evaluation_v2.sql_sandbox_init
```

只有明确加 `--execute` 才会尝试创建。执行时需要运维人员在本机进程环境中提供 `EVAL_SQL_SANDBOX_HOST`、`EVAL_SQL_SANDBOX_PORT=5432`、`PGUSER`、`PGPASSWORD` 和 `EVAL_SQL_SANDBOX_PASSWORD`。主机只能是 `localhost`、`127.0.0.1` 或项目 Compose 内的 `postgres`。目标库或专用只读角色任一已存在时都会拒绝；脚本不运行 `scripts/init_db.py`、不执行平台迁移、不改业务库。创建失败时只尝试回滚本次创建的固定数据库和角色。

创建后还要由运维配置 API 与 Worker 的同一组环境变量：

```text
EVAL_SQL_SANDBOX_TARGET_ID=local-synthetic-sql-v1
EVAL_SQL_SANDBOX_HOST=<本机或项目内 postgres>
EVAL_SQL_SANDBOX_PORT=5432
EVAL_SQL_SANDBOX_PASSWORD=<专用只读角色口令>
```

应用只从这些显式变量解析固定数据库和固定角色，不读取 `PGHOST`、`PGDATABASE` 或业务只读账号作为备用值。变量缺失、目标 ID 不一致、主机/端口不在白名单或业务库被配置成相同固定名称时，运行会在入队前拒绝。请通过项目认可的秘密配置途径提供口令；不要放进命令行、代码、运行快照或日志。

## 页面运行

管理端运行页先选 SQL 评测方案，再选择“离线规则校验”或“合成数据库只读实跑”。后者还必须明确选择 `local-synthetic-sql-v1`。当前页面选项仅代表请求意图；是否实际可用由 API 检查服务配置，缺配置会拒绝，不会回退业务库。

这份实现尚未在真实管理端或真实 PostgreSQL 上验收。纯替身测试通过也不代表本机目标已创建或模型查询已跑通。

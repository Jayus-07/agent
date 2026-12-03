"""mcp_servers/schema_adapter.py — LangChain Tool → MCP 工具元数据适配

消除手写参数漂移：MCP server 的 list_tools() 不再手写参数表，
从 LangChain tool 的 pydantic args_schema（单一事实来源）自动派生。
tool 层改参数（如 kb_id 增加枚举）→ MCP tools/list 自动同步。
"""
from typing import Any


def _json_type(pyl_type: Any) -> str:
    """JSON Schema 类型映射（pydantic v2 → JSON Schema 基本类型）。"""
    if isinstance(pyl_type, list):
        pyl_type = next((item for item in pyl_type if item != "null"), "string")
    return {
        "string": "string",
        "integer": "integer",
        "number": "number",
        "boolean": "boolean",
        "array": "array",
        "object": "object",
        "null": "null",
    }.get(pyl_type, "string")


def langchain_tool_to_mcp_meta(
    tool,
    name: str = "",
    description: str = "",
) -> dict[str, Any]:
    """从 LangChain tool 派生 MCP list_tools 条目。

    Args:
        tool: LangChain StructuredTool（含 args_schema / description / name）
        name: 覆写 MCP 工具名（tool.name 常带 _tool 后缀，MCP 侧用短名）
        description: 覆写描述（MCP 面向外部 client，可与面向 Planner 的描述不同）
    """
    parameters: dict[str, Any] = {}
    schema = (
        tool.args_schema.model_json_schema()
        if tool.args_schema is not None else {}
    )
    input_schema: dict[str, Any] = dict(schema) if schema else {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    }
    if tool.args_schema is not None:
        required = set(schema.get("required", []))
        for pname, prop in schema.get("properties", {}).items():
            # 完整保留枚举、范围、正则和嵌套项等 Schema 约束；旧式
            # `required` 标志只作为 manager.discover() 的兼容字段。
            entry: dict[str, Any] = dict(prop)
            if "type" in prop:
                entry["type"] = _json_type(prop["type"])
            entry["required"] = pname in required
            entry["description"] = prop.get("description", "")
            parameters[pname] = entry
    return {
        "name": name or tool.name,
        "description": (description or (tool.description or "")).strip(),
        "parameters": parameters,
        "input_schema": input_schema,
    }

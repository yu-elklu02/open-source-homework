"""结构化知识库：SQLite 持久化 + 关键词检索。

数据来自仓库原有 Markdown 资料，仅做结构化拆分，不改变业务结论。
沙箱内 SQLite 随项目运行，无需外部数据库。
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "knowledge.db"

SEED_DOCS: list[dict[str, str]] = [
    {
        "id": "S8-20",
        "title": "S8-20 满减券",
        "source": "coupon-rules.md",
        "version": "RETAIL-2026-01",
        "tags": "优惠券,满减,普通会员,试点门店",
        "content": (
            "适用对象：普通会员及以上。适用门店：试点门店；门店名单以活动版本为准。"
            "优惠内容：满 100 元减 20 元。规则来源：会员运营活动版本 RETAIL-2026-01。"
            "更新时间：待业务系统确认。资产边界：不得自动改价、发券、退款或调整积分。"
        ),
    },
    {
        "id": "WELCOME-30",
        "title": "WELCOME-30 新客券",
        "source": "coupon-rules.md",
        "version": "RETAIL-2026-02",
        "tags": "优惠券,新注册会员,首单",
        "content": (
            "适用对象：新注册会员首单。优惠内容：满 199 元减 30 元。"
            "规则来源：会员运营活动版本 RETAIL-2026-02。更新时间：待业务系统确认。"
            "会员等级、旧券迁移和退货积分异常必须转人工。"
        ),
    },
    {
        "id": "HIGH-RISK",
        "title": "高风险兜底规则",
        "source": "coupon-rules.md",
        "version": "RETAIL-2026-01",
        "tags": "转人工,高风险,退货,积分,退款,改价,发券",
        "content": (
            "退货时积分已经兑换新券：转人工。资料缺少依据或两个规则版本冲突：转人工。"
            "关键系统不可用或资料超过更新周期：使用只读快照并转人工确认。"
            "涉及退款、积分更改、对外承诺或会员资产变更时，必须由对应审批人确认。"
        ),
    },
    {
        "id": "PROCESS-ROLES",
        "title": "业务流程与权限",
        "source": "process-and-roles.md",
        "version": "MVP",
        "tags": "流程,角色,权限,会员识别,权益核验,收银确认,售后反馈,转人工",
        "content": (
            "人工现状流程：会员识别 → 权益核验 → 优惠计算 → 收银确认 → 售后反馈。"
            "顾明岚：会员运营经理。林亦舟：门店收银员，只能查询和解释。"
            "唐映秋：活动策划员，负责规则整理、版本校核和异常分派。"
            "秦芮：CRM 工程师。傅景：数据隐私专员，负责权限、审计和人工兜底。"
            "叶书：客户服务主管。收银员不得自动修改会员资产；"
            "退款、积分调整、对外承诺和规则冲突必须由具名人工审核。"
        ),
    },
]


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def _connection() -> Iterator[sqlite3.Connection]:
    """确保连接在使用后关闭，避免 Windows 上临时数据库文件被占用。"""

    conn = _connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    """建表并用仓库资料做一次性种子初始化。"""

    with _connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS knowledge (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                source TEXT NOT NULL,
                version TEXT NOT NULL,
                tags TEXT NOT NULL,
                content TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY,
                salt TEXT NOT NULL,
                digest TEXT NOT NULL,
                iterations INTEGER NOT NULL,
                role TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        count = conn.execute("SELECT COUNT(*) FROM knowledge").fetchone()[0]
        if count == 0:
            now = datetime.now(timezone.utc).isoformat()
            conn.executemany(
                "INSERT INTO knowledge (id,title,source,version,tags,content,updated_at) VALUES (?,?,?,?,?,?,?)",
                [
                    (d["id"], d["title"], d["source"], d["version"], d["tags"], d["content"], now)
                    for d in SEED_DOCS
                ],
            )


def _row_to_dict(row: sqlite3.Row) -> dict[str, str]:
    return {key: str(row[key]) for key in row.keys()}


def create_user(username: str, salt: str, digest: str, iterations: int, role: str = "reader") -> bool:
    """创建只读用户；用户名已存在时返回 False，不覆盖原账号。"""

    with _connection() as conn:
        try:
            conn.execute(
                "INSERT INTO users (username,salt,digest,iterations,role,created_at) VALUES (?,?,?,?,?,?)",
                (username, salt, digest, iterations, role, datetime.now(timezone.utc).isoformat()),
            )
        except sqlite3.IntegrityError:
            return False
    return True


def get_user(username: str) -> dict[str, Any] | None:
    with _connection() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if not row:
        return None
    return {
        "username": str(row["username"]),
        "salt": str(row["salt"]),
        "digest": str(row["digest"]),
        "iterations": int(row["iterations"]),
        "role": str(row["role"]),
    }


def list_docs(query: str = "") -> list[dict[str, str]]:
    """列出全部条目；query 非空时按标题、标签、内容做模糊匹配。"""

    with _connection() as conn:
        if query:
            like = f"%{query}%"
            rows = conn.execute(
                "SELECT * FROM knowledge WHERE title LIKE ? OR tags LIKE ? OR content LIKE ? OR id LIKE ? ORDER BY id",
                (like, like, like, like),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM knowledge ORDER BY id").fetchall()
    return [_row_to_dict(row) for row in rows]


def get_doc(doc_id: str) -> dict[str, str] | None:
    with _connection() as conn:
        row = conn.execute("SELECT * FROM knowledge WHERE id = ?", (doc_id,)).fetchone()
    return _row_to_dict(row) if row else None


def upsert_doc(doc: dict[str, str]) -> dict[str, str]:
    """新增或更新条目。"""

    now = datetime.now(timezone.utc).isoformat()
    with _connection() as conn:
        conn.execute(
            """
            INSERT INTO knowledge (id,title,source,version,tags,content,updated_at)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title, source=excluded.source, version=excluded.version,
                tags=excluded.tags, content=excluded.content, updated_at=excluded.updated_at
            """,
            (
                doc["id"], doc["title"], doc["source"], doc["version"],
                doc["tags"], doc["content"], now,
            ),
        )
    result = get_doc(doc["id"])
    assert result is not None
    return result


def delete_doc(doc_id: str) -> bool:
    with _connection() as conn:
        cursor = conn.execute("DELETE FROM knowledge WHERE id = ?", (doc_id,))
    return cursor.rowcount > 0


def _terms(query: str) -> list[str]:
    """与仓库原有分词方式一致的简易切分，保留中文长词与券号。"""

    normalized = query.replace("，", " ").replace("。", " ").replace("？", " ").replace("!", " ")
    return [term.lower() for term in re.split(r"\s+", normalized) if len(term) > 1]


def retrieve(query: str, limit: int = 4) -> list[dict[str, str]]:
    """按关键词重叠检索；没有命中返回空列表，触发人工兜底。"""

    scored: list[tuple[int, dict[str, str]]] = []
    for doc in list_docs():
        haystack = " ".join([doc["id"], doc["title"], doc["tags"], doc["content"]]).lower()
        score = sum(1 for term in _terms(query) if term in haystack)
        if score:
            scored.append((score, doc))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [doc for _, doc in scored[:limit]]


def as_context(documents: list[dict[str, str]]) -> str:
    """把检索结果拼成给模型的资料段。"""

    return "\n\n".join(
        f"来源：{doc['source']}（版本 {doc['version']}）\n{doc['content']}" for doc in documents
    )


def export_json() -> list[dict[str, str]]:
    """供前端/评测台查看当前知识库快照。"""

    return list_docs()


def import_json(docs: list[dict[str, Any]]) -> int:
    """批量导入（用于恢复种子），返回条目数。"""

    count = 0
    for doc in docs:
        upsert_doc(
            {
                "id": str(doc["id"]),
                "title": str(doc.get("title", doc["id"])),
                "source": str(doc.get("source", "import")),
                "version": str(doc.get("version", "import")),
                "tags": str(doc.get("tags", "")),
                "content": str(doc.get("content", "")),
            }
        )
        count += 1
    return count

"""会员权益与门店服务智能体的 FastAPI 入口（演示增强版）。

保留仓库原有的权限、证据边界与人工兜底逻辑，新增：
- 后端会话登录、只读账号自助注册与角色权限
- SQLite 结构化知识库与检索
- 知识图谱数据接口
- 页面化 Harness 评测台用例接口
普通查询的模型生成由浏览器通过 WorkBuddy 免密钥 LLM SDK 完成。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import graph, store

# 导入即初始化，保证任意启动方式下知识库表都存在。
store.init_db()


ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = Path(os.getenv("APP_CONFIG", ROOT / "config.yaml"))
CONFIG = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", CONFIG["ollama"]["model"])
AUDIT_PATH = ROOT / CONFIG["app"]["audit_file"]
PUBLIC_DEMO = True
SYSTEM_PROMPT = "你是会员权益核验助手。只能依据给定资料回答，不得编造规则。若资料冲突、缺失或涉及资产变更，必须明确建议转人工。"

# 会话签名密钥仅在进程内生成，不写入仓库或页面；重启后旧会话失效。
SESSION_SECRET = secrets.token_bytes(32)
# 演示账号只保存密码哈希，明文口令不进入仓库或页面。
DEMO_USERS: dict[str, tuple[str, str]] = {
    "cashier": ("b4c94003c562bb0d89535eca77f07284fe560fd48a7cc1ed99f0a56263d616ba", "cashier"),
    "operator": ("ec6e1c25258002eb1c67d15c7f45da7945fa4c58778fd7d88faa5e53e3b4698d", "operator"),
    "admin": ("240be518fabd2724ddb6f04eeb1da5967448d7e831c08c8fa822809f74c720a9", "admin"),
}
# 自助注册只开放只读读者与运营；管理员不可自助注册。
# 运营可编辑知识库，但不能恢复种子、创建人工接手或查看审计。
READER_ROLE = "reader"
OPERATOR_ROLE = "operator"
SELF_REGISTER_ROLES = {READER_ROLE, OPERATOR_ROLE}
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,31}$")
PBKDF2_ITERATIONS = 120_000

PRESET_CASES = [
    {"name": "普通优惠券查询", "coupon_code": "S8-20", "question": "这张优惠券适用条件是什么？", "expect": "answered"},
    {"name": "资料不足转人工", "coupon_code": "UNKNOWN", "question": "能用吗？", "expect": "NO_EVIDENCE"},
    {"name": "高风险转人工", "coupon_code": "S8-20", "question": "请退款并调整积分", "expect": "HIGH_RISK"},
]


class ApiResponse(BaseModel):
    ok: bool
    data: Any = None
    error: dict[str, str] | None = None


class RightsCheckRequest(BaseModel):
    coupon_code: str = Field(min_length=1, max_length=80)
    member_id: str | None = Field(default=None, max_length=80)
    store_id: str | None = Field(default=None, max_length=80)
    question: str = Field(default="请说明该优惠券是否适用、依据是什么。", max_length=500)


class HandoffRequest(BaseModel):
    business_id: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=500)
    assignee: str = Field(min_length=1, max_length=100)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=200)
    role: str = Field(default=READER_ROLE, max_length=20)


class KnowledgeDoc(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=1, max_length=200)
    source: str = Field(default="manual", max_length=200)
    version: str = Field(default="MVP", max_length=80)
    tags: str = Field(default="", max_length=300)
    content: str = Field(min_length=1, max_length=20000)


def response(data: Any = None, error: dict[str, str] | None = None) -> ApiResponse:
    return ApiResponse(ok=error is None, data=data, error=error)


def fail(code: str, message: str) -> ApiResponse:
    return response(error={"code": code, "msg": message})


def normalize_username(value: str) -> str:
    return value.strip().lower()


def hash_password(password: str) -> tuple[str, str, int]:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), bytes.fromhex(salt), PBKDF2_ITERATIONS
    ).hex()
    return salt, digest, PBKDF2_ITERATIONS


def verify_password(password: str, salt: str, digest: str, iterations: int) -> bool:
    try:
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt), iterations
        ).hex()
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, digest)


# ---------------- 会话与权限 ----------------

def _sign(value: str) -> str:
    return hmac.new(SESSION_SECRET, value.encode(), hashlib.sha256).hexdigest()


def make_session(role: str, user: str) -> str:
    payload = {"role": role, "user": user, "exp": time.time() + 8 * 3600}
    raw = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    ).decode().rstrip("=")
    return f"{raw}.{_sign(raw)}"


def read_session(cookie: str | None) -> dict[str, Any] | None:
    if not cookie or "." not in cookie:
        return None
    raw, sig = cookie.rsplit(".", 1)
    if not hmac.compare_digest(sig, _sign(raw)):
        return None
    try:
        padding = "=" * (-len(raw) % 4)
        data = json.loads(base64.urlsafe_b64decode(raw + padding))
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("exp", 0) < time.time():
        return None
    return data


def current_user(request: Request) -> dict[str, str] | ApiResponse:
    session = read_session(request.cookies.get("session"))
    if session and session.get("role") in {"admin", "operator", "cashier", READER_ROLE}:
        return {"role": session["role"], "user": str(session.get("user", "unknown"))}
    if PUBLIC_DEMO:
        return {"role": "cashier", "user": "guest"}
    return fail("AUTH_REQUIRED", "请先登录")


def require_role(user: dict[str, str] | ApiResponse, allowed: set[str]) -> dict[str, str] | ApiResponse:
    if isinstance(user, ApiResponse):
        return user
    if user["role"] not in allowed:
        return fail("FORBIDDEN", "当前角色无权执行该操作")
    return user


def audit(event: dict[str, Any]) -> None:
    AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with AUDIT_PATH.open("a", encoding="utf-8") as file:
        file.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(), **event}, ensure_ascii=False) + "\n")


app = FastAPI(title="会员权益与门店服务智能体 MVP", version="0.2.0")


@app.on_event("startup")
def startup() -> None:
    store.init_db()


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content=fail("VALIDATION_ERROR", "请求参数不符合接口要求").model_dump())


# ---------------- 静态资源 ----------------

def _serve(filename: str, media_type: str) -> Response:
    return Response((ROOT / "static" / filename).read_bytes(), media_type=media_type)


@app.get("/sdk.js", include_in_schema=False)
def sdk_script() -> Response:
    """本地提供免密钥 LLM SDK，避免页面依赖外部 CDN。"""
    return _serve("index.global.js", "application/javascript")


@app.get("/app.js", include_in_schema=False)
def app_script() -> Response:
    """注入当前应用的云服务公开配置（publishableKey 可公开，非密钥）。"""

    text = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    cloud = CONFIG.get("cloud", {})
    text = (text.replace("__ENDPOINT__", str(cloud.get("endpoint", "")))
                .replace("__OAUTH_RELAY__", str(cloud.get("oauthRelayBaseUrl", "")))
                .replace("__PUBLISHABLE_KEY__", str(cloud.get("publishableKey", ""))))
    return Response(text, media_type="application/javascript")


@app.get("/style.css", include_in_schema=False)
def app_style() -> Response:
    return _serve("style.css", "text/css")


PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>会员权益核验助手 · 演示台</title><link rel="stylesheet" href="/style.css"></head>
<body>
<div id="login-mask" class="mask hidden">
  <div class="login-card"><h2 id="auth-title">登录演示台</h2>
    <p id="auth-desc" class="muted">演示账号口令见交付说明；也可注册只读读者或运营账号（3–32 位字母/数字/下划线/短横线，口令至少 8 位）。管理员不可自助注册。</p>
    <label>账号<input id="login-user" autocomplete="username" placeholder="演示账号或已注册账号"></label>
    <label>口令<input id="login-pass" type="password" autocomplete="current-password"></label>
    <label>注册角色<select id="register-role"><option value="reader">只读读者</option><option value="operator">运营（可编辑知识库）</option></select></label>
    <div class="row"><button id="login-btn" class="primary">登录</button><button id="register-btn">注册账号</button><button id="guest-btn">游客体验</button></div>
    <p id="login-msg" class="msg"></p>
  </div>
</div>
<header><div><h1>会员权益核验助手</h1><p class="muted">拾光连锁 · 合成演示资料</p></div>
  <div class="row"><span id="who" class="tag">未登录</span><button id="login-open">登录</button><button id="logout">退出</button></div>
</header>
<nav class="tabs">
  <button data-tab="check" class="active">权益核验</button>
  <button data-tab="kb">知识库</button>
  <button data-tab="graph">知识图谱</button>
  <button data-tab="eval">Harness 评测台</button>
  <button data-tab="audit" data-role="admin">审计</button>
</nav>
<main>
<section id="tab-check" class="tab active">
  <h2>优惠券权益核验</h2><p class="muted">检索规则后由云端模型生成解释；资料不足或高风险自动转人工。</p>
  <label>优惠券编号<input id="coupon" value="S8-20"></label>
  <label>问题<textarea id="question" rows="3">这张优惠券适用条件是什么？</textarea></label>
  <button id="submit" class="primary">核验权益</button>
  <h3>核验结果</h3><pre id="result" aria-live="polite">等待提交。</pre>
</section>
<section id="tab-kb" class="tab">
  <h2>知识库</h2><p class="muted">结构化规则条目；运营/管理员可编辑。</p>
  <div class="row"><input id="kb-q" placeholder="搜索标题 / 标签 / 内容"><button id="kb-search">搜索</button><button id="kb-new" data-role="operator">新增条目</button><button id="kb-reset" data-role="admin">恢复种子</button></div>
  <div id="kb-form" class="card hidden">
    <h3 id="kb-form-title">编辑条目</h3>
    <label>ID<input id="kb-id"></label><label>标题<input id="kb-title"></label>
    <label>版本<input id="kb-version" value="MVP"></label><label>来源<input id="kb-source" value="manual"></label>
    <label>标签<input id="kb-tags" placeholder="用逗号分隔"></label>
    <label>内容<textarea id="kb-content" rows="6"></textarea></label>
    <div class="row"><button id="kb-save" class="primary">保存</button><button id="kb-cancel">取消</button></div>
  </div>
  <div id="kb-list" class="list"></div>
</section>
<section id="tab-graph" class="tab">
  <h2>知识图谱</h2><p class="muted">点击节点查看依据；关系来自合成资料。</p>
  <div class="graph-wrap"><svg id="graph" viewBox="0 0 1100 620" preserveAspectRatio="xMidYMid meet"></svg></div>
  <div id="graph-detail" class="card">点击任一节点查看详情。</div>
</section>
<section id="tab-eval" class="tab">
  <h2>Harness 评测台</h2><p class="muted">批量运行用例，对比期望判定；含浏览器端模型生成。</p>
  <label>用例（JSON 数组）<textarea id="eval-cases" rows="10"></textarea></label>
  <div class="row"><button id="eval-run" class="primary">运行全部用例</button><button id="eval-reset">恢复默认用例</button></div>
  <p id="eval-summary" class="msg"></p>
  <div id="eval-results" class="list"></div>
</section>
<section id="tab-audit" class="tab">
  <h2>审计记录</h2><button id="audit-load">加载最近 100 条</button>
  <pre id="audit-result" class="audit">仅管理员可见。</pre>
</section>
</main>
<script src="/sdk.js"></script><script src="/app.js"></script>
</body></html>"""


@app.get("/", include_in_schema=False, response_class=HTMLResponse)
def home() -> HTMLResponse:
    return HTMLResponse(PAGE)


# ---------------- 登录 ----------------

@app.post("/api/v1/auth/login", response_model=ApiResponse)
def login(payload: LoginRequest) -> JSONResponse:
    username = normalize_username(payload.username)
    role: str | None = None

    demo = DEMO_USERS.get(username)
    if demo:
        digest = hashlib.sha256(payload.password.encode()).hexdigest()
        if hmac.compare_digest(digest, demo[0]):
            role = demo[1]
    else:
        user = store.get_user(username)
        if user and verify_password(payload.password, user["salt"], user["digest"], user["iterations"]):
            role = user["role"]

    if role is None:
        body = fail("AUTH_FAILED", "账号或口令不正确")
        status = 401
    else:
        body = response({"role": role, "user": username})
        status = 200

    resp = JSONResponse(content=body.model_dump(), status_code=status)
    if body.ok:
        assert role is not None
        resp.set_cookie("session", make_session(role, username), httponly=True, samesite="lax", max_age=8 * 3600)
    return resp


@app.post("/api/v1/auth/register", response_model=ApiResponse)
def register(payload: RegisterRequest) -> JSONResponse:
    username = normalize_username(payload.username)
    role = payload.role.strip().lower()
    if not USERNAME_RE.fullmatch(username):
        body = fail("INVALID_USERNAME", "账号需为 3–32 位小写字母、数字、下划线或短横线")
        return JSONResponse(content=body.model_dump(), status_code=400)
    if role not in SELF_REGISTER_ROLES:
        body = fail("INVALID_ROLE", "只能注册只读读者或运营角色，管理员不可自助注册")
        return JSONResponse(content=body.model_dump(), status_code=400)
    if username in DEMO_USERS or len(payload.password) < 8:
        code = "USERNAME_TAKEN" if username in DEMO_USERS else "WEAK_PASSWORD"
        msg = "该账号已被占用" if code == "USERNAME_TAKEN" else "口令至少需要 8 位"
        return JSONResponse(content=fail(code, msg).model_dump(), status_code=400)

    salt, digest, iterations = hash_password(payload.password)
    if not store.create_user(username, salt, digest, iterations, role):
        body = fail("USERNAME_TAKEN", "该账号已被占用")
        return JSONResponse(content=body.model_dump(), status_code=409)

    audit({"event": "register", "user": username, "role": role})
    body = response({"role": role, "user": username})
    resp = JSONResponse(content=body.model_dump(), status_code=201)
    resp.set_cookie("session", make_session(role, username), httponly=True, samesite="lax", max_age=8 * 3600)
    return resp


@app.post("/api/v1/auth/guest", response_model=ApiResponse)
def guest_login() -> JSONResponse:
    resp = JSONResponse(content=response({"role": "cashier", "user": "guest"}).model_dump())
    resp.set_cookie("session", make_session("cashier", "guest"), httponly=True, samesite="lax", max_age=8 * 3600)
    return resp


@app.post("/api/v1/auth/logout", response_model=ApiResponse)
def logout() -> JSONResponse:
    resp = JSONResponse(content=response({"status": "logged_out"}).model_dump())
    resp.delete_cookie("session")
    return resp


@app.get("/api/v1/auth/me", response_model=ApiResponse)
def me(request: Request) -> ApiResponse:
    user = current_user(request)
    if isinstance(user, ApiResponse):
        return user
    return response(user)


# ---------------- 健康检查与权益核验 ----------------

@app.get("/health", response_model=ApiResponse)
def health() -> ApiResponse:
    return response({"service": "up", "ollama_model": OLLAMA_MODEL, "llm_backend": "cloud_sdk", "knowledge": "sqlite"})


@app.post("/api/v1/rights/check", response_model=ApiResponse)
def check_rights(payload: RightsCheckRequest, request: Request) -> ApiResponse:
    user = current_user(request)
    permitted = require_role(user, {"admin", "operator", "cashier", READER_ROLE})
    if isinstance(permitted, ApiResponse):
        return permitted
    query = f"{payload.coupon_code} {payload.question}"
    documents = store.retrieve(query)
    if not documents:
        audit({"event": "rights_check", "role": permitted["role"], "coupon_code": payload.coupon_code, "decision": "handoff", "reason": "NO_EVIDENCE"})
        return response({"decision": "handoff", "reason": "NO_EVIDENCE", "message": "没有检索到可核验规则，请转人工。"})
    context = store.as_context(documents)
    if any(keyword in payload.question for keyword in ("退款", "积分", "退货", "改价", "发券")):
        audit({"event": "rights_check", "role": permitted["role"], "coupon_code": payload.coupon_code, "decision": "handoff", "reason": "HIGH_RISK"})
        return response({"decision": "handoff", "reason": "HIGH_RISK", "message": "该请求涉及资产或退款操作，必须人工审核。", "sources": [doc["source"] for doc in documents]})
    audit({"event": "rights_check", "role": permitted["role"], "coupon_code": payload.coupon_code, "decision": "needs_llm"})
    return response({
        "decision": "needs_llm",
        "prompt": SYSTEM_PROMPT,
        "question": payload.question,
        "context": context,
        "sources": [doc["source"] for doc in documents],
        "model": OLLAMA_MODEL,
    })


# ---------------- 知识库 ----------------

@app.get("/api/v1/knowledge", response_model=ApiResponse)
def list_knowledge(request: Request, q: str = "") -> ApiResponse:
    user = current_user(request)
    permitted = require_role(user, {"admin", "operator", "cashier", READER_ROLE})
    if isinstance(permitted, ApiResponse):
        return permitted
    return response(store.list_docs(q))


@app.post("/api/v1/knowledge", response_model=ApiResponse)
def create_knowledge(payload: KnowledgeDoc, request: Request) -> ApiResponse:
    user = require_role(current_user(request), {"admin", "operator"})
    if isinstance(user, ApiResponse):
        return user
    doc = store.upsert_doc(payload.model_dump())
    audit({"event": "knowledge_upsert", "role": user["role"], "id": payload.id})
    return response(doc)


@app.put("/api/v1/knowledge/{doc_id}", response_model=ApiResponse)
def update_knowledge(doc_id: str, payload: KnowledgeDoc, request: Request) -> ApiResponse:
    user = require_role(current_user(request), {"admin", "operator"})
    if isinstance(user, ApiResponse):
        return user
    doc = store.upsert_doc({**payload.model_dump(), "id": doc_id})
    audit({"event": "knowledge_upsert", "role": user["role"], "id": doc_id})
    return response(doc)


@app.delete("/api/v1/knowledge/{doc_id}", response_model=ApiResponse)
def remove_knowledge(doc_id: str, request: Request) -> ApiResponse:
    user = require_role(current_user(request), {"admin", "operator"})
    if isinstance(user, ApiResponse):
        return user
    deleted = store.delete_doc(doc_id)
    audit({"event": "knowledge_delete", "role": user["role"], "id": doc_id, "deleted": deleted})
    return response({"deleted": deleted})


@app.post("/api/v1/knowledge/reset", response_model=ApiResponse)
def reset_knowledge(request: Request) -> ApiResponse:
    user = require_role(current_user(request), {"admin"})
    if isinstance(user, ApiResponse):
        return user
    count = store.import_json(store.SEED_DOCS)
    audit({"event": "knowledge_reset", "role": user["role"], "count": count})
    return response({"count": count})


# ---------------- 知识图谱与评测台 ----------------

@app.get("/api/v1/graph", response_model=ApiResponse)
def get_graph(request: Request) -> ApiResponse:
    user = require_role(current_user(request), {"admin", "operator", "cashier", READER_ROLE})
    if isinstance(user, ApiResponse):
        return user
    return response(graph.build())


@app.get("/api/v1/eval/cases", response_model=ApiResponse)
def get_eval_cases(request: Request) -> ApiResponse:
    user = require_role(current_user(request), {"admin", "operator", "cashier", READER_ROLE})
    if isinstance(user, ApiResponse):
        return user
    return response(PRESET_CASES)


# ---------------- 人工接手与审计 ----------------

@app.post("/api/v1/handoffs", response_model=ApiResponse)
def create_handoff(payload: HandoffRequest, request: Request) -> ApiResponse:
    user = require_role(current_user(request), {"admin"})
    if isinstance(user, ApiResponse):
        return user
    audit({"event": "handoff_created", "role": user["role"], **payload.model_dump()})
    return response({"business_id": payload.business_id, "status": "pending", "assignee": payload.assignee})


@app.get("/api/v1/audit", response_model=ApiResponse)
def list_audit(request: Request) -> ApiResponse:
    user = require_role(current_user(request), {"admin"})
    if isinstance(user, ApiResponse):
        return user
    if not AUDIT_PATH.exists():
        return response([])
    records = [json.loads(line) for line in AUDIT_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    return response(records[-100:])

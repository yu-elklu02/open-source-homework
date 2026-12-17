"""会员权益智能体增强版的自动化回归测试。"""

from __future__ import annotations

import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main, store


class AgentApiTests(unittest.TestCase):
    """验证角色注册、权限边界、知识库与转人工逻辑。"""

    def setUp(self) -> None:
        """隔离数据库与审计文件，避免测试污染真实运行数据。"""

        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(store, "DB_PATH", Path(self.temp_dir.name) / "knowledge.db")
        self.audit_patch = patch.object(main, "AUDIT_PATH", Path(self.temp_dir.name) / "audit.jsonl")
        self.db_patch.start()
        self.audit_patch.start()
        store.init_db()
        self.client = TestClient(main.app)

    def tearDown(self) -> None:
        """恢复补丁并清理临时目录。"""

        self.audit_patch.stop()
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def client_for(self, role: str) -> TestClient:
        """创建具备指定角色的测试客户端，不使用任何明文演示口令。"""

        client = TestClient(main.app)
        if role == "admin":
            client.cookies.set("session", main.make_session("admin", "test-admin"))
            return client
        username = f"test_{role}_{uuid.uuid4().hex[:8]}"
        result = client.post(
            "/api/v1/auth/register",
            json={"username": username, "password": "TestPass123", "role": role},
        )
        self.assertTrue(result.json()["ok"], result.text)
        return client

    def test_health_has_unified_envelope(self) -> None:
        body = self.client.get("/health").json()
        self.assertTrue(body["ok"])
        self.assertIsNone(body["error"])
        self.assertEqual(body["data"]["service"], "up")

    def test_invalid_request_uses_unified_error(self) -> None:
        body = self.client.post("/api/v1/rights/check", json={"coupon_code": ""}).json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"]["code"], "VALIDATION_ERROR")
        self.assertIsNone(body["data"])

    def test_reader_cannot_write_or_audit(self) -> None:
        client = self.client_for("reader")
        self.assertEqual(
            client.post("/api/v1/knowledge", json={"id": "X1", "title": "t", "content": "c"}).json()["error"]["code"],
            "FORBIDDEN",
        )
        self.assertEqual(client.get("/api/v1/audit").json()["error"]["code"], "FORBIDDEN")
        self.assertEqual(
            client.post("/api/v1/handoffs", json={"business_id": "B-1", "reason": "r", "assignee": "a"}).json()["error"]["code"],
            "FORBIDDEN",
        )

    def test_operator_can_edit_knowledge_but_not_audit_or_handoff(self) -> None:
        client = self.client_for("operator")
        doc = {"id": "OP-1", "title": "t", "source": "manual", "version": "MVP", "tags": "x", "content": "c"}
        self.assertTrue(client.post("/api/v1/knowledge", json=doc).json()["ok"])
        self.assertTrue(client.put("/api/v1/knowledge/OP-1", json=doc).json()["ok"])
        self.assertTrue(client.delete("/api/v1/knowledge/OP-1").json()["data"]["deleted"])
        self.assertEqual(client.post("/api/v1/knowledge/reset").json()["error"]["code"], "FORBIDDEN")
        self.assertEqual(client.get("/api/v1/audit").json()["error"]["code"], "FORBIDDEN")
        self.assertEqual(
            client.post("/api/v1/handoffs", json={"business_id": "B-2", "reason": "r", "assignee": "a"}).json()["error"]["code"],
            "FORBIDDEN",
        )

    def test_admin_can_audit_and_assign_handoff(self) -> None:
        client = self.client_for("admin")
        self.assertTrue(client.get("/api/v1/audit").json()["ok"])
        body = client.post(
            "/api/v1/handoffs",
            json={"business_id": "B-3", "reason": "规则冲突", "assignee": "运营经理"},
        ).json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["data"]["status"], "pending")

    def test_admin_role_cannot_self_register(self) -> None:
        body = self.client.post(
            "/api/v1/auth/register",
            json={"username": "try_admin", "password": "TestPass123", "role": "admin"},
        ).json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"]["code"], "INVALID_ROLE")

    def test_no_evidence_hands_off_without_model_prompt(self) -> None:
        client = self.client_for("reader")
        with patch.object(store, "retrieve", return_value=[]):
            body = client.post(
                "/api/v1/rights/check",
                json={"coupon_code": "UNKNOWN", "question": "能用吗？"},
            ).json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["data"]["reason"], "NO_EVIDENCE")
        self.assertNotIn("prompt", body["data"])

    def test_high_risk_action_hands_off_without_model_prompt(self) -> None:
        client = self.client_for("reader")
        docs = [{"source": "rules.md", "version": "TEST", "content": "积分规则"}]
        with patch.object(store, "retrieve", return_value=docs):
            body = client.post(
                "/api/v1/rights/check",
                json={"coupon_code": "S8-20", "question": "请退款并调整积分"},
            ).json()
        self.assertEqual(body["data"]["reason"], "HIGH_RISK")
        self.assertNotIn("prompt", body["data"])

    def test_supported_query_returns_grounded_context(self) -> None:
        client = self.client_for("reader")
        docs = [{"source": "rules.md", "version": "TEST", "content": "满100减20"}]
        with patch.object(store, "retrieve", return_value=docs):
            body = client.post(
                "/api/v1/rights/check",
                json={"coupon_code": "S8-20", "question": "适用条件是什么？"},
            ).json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["data"]["decision"], "needs_llm")
        self.assertEqual(body["data"]["sources"], ["rules.md"])
        self.assertIn("满100减20", body["data"]["context"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

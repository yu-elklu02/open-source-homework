"""会员权益智能体 API 的自动化回归测试。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main


class AgentApiTests(unittest.TestCase):
    """验证权限、证据边界、模型调用和人工兜底。"""

    def setUp(self) -> None:
        """创建隔离的审计文件和测试客户端。"""

        self.temp_dir = tempfile.TemporaryDirectory()
        self.audit_patch = patch.object(main, "AUDIT_PATH", Path(self.temp_dir.name) / "audit.jsonl")
        self.audit_patch.start()
        self.client = TestClient(main.app)

    def tearDown(self) -> None:
        """释放审计路径补丁和临时目录。"""

        self.audit_patch.stop()
        self.temp_dir.cleanup()

    def headers(self, role: str = "cashier") -> dict[str, str]:
        """返回指定演示角色的认证头。"""

        return {"Authorization": f"Bearer {role}-dev-token"}

    def test_health_has_unified_envelope(self) -> None:
        """健康检查应返回统一成功结构。"""

        body = self.client.get("/health").json()
        self.assertTrue(body["ok"])
        self.assertIsNone(body["error"])
        self.assertEqual(body["data"]["service"], "up")

    def test_missing_token_is_rejected(self) -> None:
        """缺少访问口令时不得执行查询。"""

        body = self.client.post("/api/v1/rights/check", json={"coupon_code": "S8-20"}).json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"]["code"], "AUTH_REQUIRED")

    def test_cashier_cannot_read_audit(self) -> None:
        """收银角色不能读取审计记录。"""

        body = self.client.get("/api/v1/audit", headers=self.headers()).json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"]["code"], "FORBIDDEN")

    def test_cashier_cannot_assign_handoff(self) -> None:
        """收银角色不能指定人工接手责任人。"""

        body = self.client.post(
            "/api/v1/handoffs",
            headers=self.headers(),
            json={"business_id": "B-1", "reason": "规则冲突", "assignee": "运营"},
        ).json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"]["code"], "FORBIDDEN")

    def test_invalid_request_uses_unified_error(self) -> None:
        """无效请求应映射为统一参数错误，而非 FastAPI 默认结构。"""

        body = self.client.post("/api/v1/rights/check", headers=self.headers(), json={"coupon_code": ""}).json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"]["code"], "VALIDATION_ERROR")
        self.assertIsNone(body["data"])

    def test_no_evidence_hands_off_without_calling_model(self) -> None:
        """无证据时必须转人工并确保模型没有机会猜测。"""

        with patch.object(main, "retrieve", return_value=[]), patch.object(main, "call_ollama") as model:
            body = self.client.post(
                "/api/v1/rights/check", headers=self.headers(),
                json={"coupon_code": "UNKNOWN", "question": "能用吗？"},
            ).json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["data"]["reason"], "NO_EVIDENCE")
        model.assert_not_called()

    def test_high_risk_action_hands_off_without_calling_model(self) -> None:
        """退款/积分类请求即使检索到资料也必须人工审核。"""

        docs = [{"source": "rules.md", "content": "积分规则"}]
        with patch.object(main, "retrieve", return_value=docs), patch.object(main, "call_ollama") as model:
            body = self.client.post(
                "/api/v1/rights/check", headers=self.headers(),
                json={"coupon_code": "S8-20", "question": "请退款并调整积分"},
            ).json()
        self.assertEqual(body["data"]["reason"], "HIGH_RISK")
        model.assert_not_called()

    def test_supported_read_only_query_calls_model_and_returns_source(self) -> None:
        """只读且有依据的请求应调用模型并返回来源。"""

        docs = [{"source": "rules.md", "content": "满100减20"}]
        with patch.object(main, "retrieve", return_value=docs), patch.object(main, "call_ollama", return_value="满100减20") as model:
            body = self.client.post(
                "/api/v1/rights/check", headers=self.headers(),
                json={"coupon_code": "S8-20", "question": "适用条件是什么？"},
            ).json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["data"]["decision"], "answered")
        self.assertEqual(body["data"]["sources"], ["rules.md"])
        model.assert_called_once()

    def test_model_failure_hands_off(self) -> None:
        """模型不可用时应安全转人工，不返回异常堆栈。"""

        docs = [{"source": "rules.md", "content": "满100减20"}]
        with patch.object(main, "retrieve", return_value=docs), patch.object(main, "call_ollama", side_effect=TimeoutError):
            body = self.client.post(
                "/api/v1/rights/check", headers=self.headers(),
                json={"coupon_code": "S8-20", "question": "适用条件是什么？"},
            ).json()
        self.assertEqual(body["data"]["reason"], "LLM_UNAVAILABLE")
        self.assertNotIn("Traceback", str(body))

    def test_operator_can_create_handoff(self) -> None:
        """运营角色可创建有责任人的人工接手记录。"""

        body = self.client.post(
            "/api/v1/handoffs", headers=self.headers("operator"),
            json={"business_id": "B-2", "reason": "规则版本待核", "assignee": "运营经理"},
        ).json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["data"]["status"], "pending")


if __name__ == "__main__":
    unittest.main(verbosity=2)

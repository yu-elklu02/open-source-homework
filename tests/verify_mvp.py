"""使用标准库验证运行中服务的健康检查与三类核验判定。"""

from __future__ import annotations

import json
import urllib.request


BASE = "http://127.0.0.1:8000"


def request(path: str, body: dict | None = None) -> dict:
    """发送测试请求并返回 JSON；连接失败时让脚本以非零状态退出。"""

    data = json.dumps(body).encode() if body is not None else None
    request_object = urllib.request.Request(
        BASE + path,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(request_object, timeout=10) as response:
        return json.loads(response.read().decode())


assert request("/health")["ok"] is True
normal = request("/api/v1/rights/check", {"coupon_code": "S8-20", "question": "这张优惠券适用条件是什么？"})
assert normal["ok"] is True and normal["data"]["decision"] == "needs_llm"
no_evidence = request("/api/v1/rights/check", {"coupon_code": "UNKNOWN", "question": "能用吗？"})
assert no_evidence["ok"] is True and no_evidence["data"]["reason"] == "NO_EVIDENCE"
high_risk = request("/api/v1/rights/check", {"coupon_code": "S8-20", "question": "请退款并调整积分"})
assert high_risk["ok"] is True and high_risk["data"]["reason"] == "HIGH_RISK"
print("MVP verification passed")

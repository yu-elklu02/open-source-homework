"""知识图谱：根据仓库合成资料构建节点与关系，供前端可视化。"""

from __future__ import annotations

from typing import Any

from . import store

GROUPS = {
    "coupon": "优惠券",
    "rule": "规则",
    "source": "规则来源",
    "role": "角色",
    "process": "流程",
    "risk": "风险与人工",
}


def build() -> dict[str, Any]:
    """返回 {groups, nodes, edges}；节点详情直接取自知识库条目。"""

    docs = {doc["id"]: doc for doc in store.list_docs()}
    nodes: list[dict[str, str]] = []
    edges: list[dict[str, str]] = []

    def add(node_id: str, group: str, label: str, detail: str) -> None:
        nodes.append({"id": node_id, "group": group, "label": label, "detail": detail})

    def link(source: str, target: str, label: str) -> None:
        edges.append({"source": source, "target": target, "label": label})

    # 优惠券与规则
    for coupon_id, label, detail_key in [
        ("S8-20", "S8-20 满减券", "S8-20"),
        ("WELCOME-30", "WELCOME-30 新客券", "WELCOME-30"),
    ]:
        doc = docs.get(detail_key)
        detail = doc["content"] if doc else "暂无资料"
        add(coupon_id, "coupon", label, detail)

    add("RULE-20", "rule", "满 100 减 20", "适用普通会员及以上，试点门店，以活动版本为准。")
    add("RULE-30", "rule", "满 199 减 30", "新注册会员首单适用。")
    add("RULE-RISK", "rule", "高风险兜底规则", docs["HIGH-RISK"]["content"] if "HIGH-RISK" in docs else "暂无资料")
    add("SRC-01", "source", "RETAIL-2026-01", "会员运营活动版本 01。")
    add("SRC-02", "source", "RETAIL-2026-02", "会员运营活动版本 02。")
    link("S8-20", "RULE-20", "优惠内容")
    link("WELCOME-30", "RULE-30", "优惠内容")
    link("RULE-20", "SRC-01", "规则来源")
    link("RULE-30", "SRC-02", "规则来源")
    link("RULE-RISK", "SRC-01", "同源")

    # 业务流程
    for step_id, label in [
        ("P-ID", "会员识别"),
        ("P-CHECK", "权益核验"),
        ("P-CALC", "优惠计算"),
        ("P-POS", "收银确认"),
        ("P-AFTER", "售后反馈"),
    ]:
        add(step_id, "process", label, "人工现状流程中的一个环节。")
    for a, b in [("P-ID", "P-CHECK"), ("P-CHECK", "P-CALC"), ("P-CALC", "P-POS"), ("P-POS", "P-AFTER")]:
        link(a, b, "流转")

    # 角色
    for role_id, label, detail in [
        ("R-GU", "顾明岚", "会员运营经理，负责业务目标、试点和改进负责人。"),
        ("R-LIN", "林亦舟", "门店收银员，只能查询和解释，不得自动修改会员资产。"),
        ("R-TANG", "唐映秋", "活动策划员，负责规则整理、版本校核和异常分派。"),
        ("R-QIN", "秦芮", "CRM 工程师，负责 CRM、POS、小程序和数据版本。"),
        ("R-FU", "傅景", "数据隐私专员，负责权限、审计和人工兜底。"),
        ("R-YE", "叶书", "客户服务主管，负责投诉受理和服务结果验收。"),
    ]:
        add(role_id, "role", label, detail)
    link("R-LIN", "P-CHECK", "现场核验")
    link("R-LIN", "P-POS", "收银确认")
    link("R-TANG", "RULE-20", "版本校核")
    link("R-TANG", "RULE-30", "版本校核")
    link("R-QIN", "P-ID", "系统支持")
    link("R-QIN", "P-CALC", "系统支持")
    link("R-FU", "P-AFTER", "审计与兜底")
    link("R-YE", "P-AFTER", "投诉受理")

    # 风险与人工
    for risk_id, label, detail in [
        ("K-POINTS", "退货积分已兑换新券", "必须转人工。"),
        ("K-EVIDENCE", "资料缺失或版本冲突", "必须转人工，不让模型猜测。"),
        ("K-ASSET", "退款/积分/改价/发券", "涉及资产变更，必须具名审批人确认。"),
        ("K-HANDOFF", "人工兜底", "由傅景负责权限、审计和人工兜底。"),
        ("K-APPROVER", "具名审批人", "退款、积分调整、对外承诺和规则冲突的审批角色。"),
    ]:
        add(risk_id, "risk", label, detail)
    link("WELCOME-30", "K-POINTS", "退货积分异常")
    link("RULE-RISK", "K-EVIDENCE", "资料/版本")
    link("K-POINTS", "K-HANDOFF", "转人工")
    link("K-EVIDENCE", "K-HANDOFF", "转人工")
    link("K-ASSET", "K-APPROVER", "审批")
    link("R-FU", "K-HANDOFF", "负责")

    return {"groups": GROUPS, "nodes": nodes, "edges": edges}

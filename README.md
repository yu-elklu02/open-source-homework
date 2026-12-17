# 拾光连锁｜会员权益与门店服务

FDE 业务挖掘与现场调研提交材料。

## 项目选题

会员优惠券适用规则核验助手（只读）。

项目面向门店收银员，帮助核对优惠券适用条件、规则版本、更新时间和依据来源。系统只提供可追溯解释和收银辅助，不自动改价、发券、退款、调整积分或修改会员资料。

## 目录

- `docs/会员权益与门店服务-业务挖掘报告.md`：阶段 01 业务挖掘报告
- `docs/会员权益与门店服务-现场调研报告.md`：阶段 02 现场调研报告
- `docs/discovery-report.md`：软件导出的完整访谈与需求发现报告
- `docs/会员权益与门店服务-现状流程图.md`：当前人工流程图、角色与系统说明
- `docs/原有资料/`：网站导出的四份可核对资料
- `tests/test_agent.py`：角色注册、权限边界与转人工判定回归测试
- `docs/测试工具使用报告.md`：测试工具、覆盖范围和运行方法
- `docs/evidence/`：开源贡献佐证材料及其范围说明

## 关键约束

- 退货积分已兑换新券、资料缺少依据、规则版本冲突或关键系统不可用时必须转人工。
- 涉及退款、积分更改、对外承诺或会员资产变更时，必须由对应审批人确认。
- 未核实的节点耗时、权限字段、审核时限和正式留存期限保持为“待补证据”，不把训练假设写成真实业务事实。

## 资料说明

本项目材料来自 FDE 训练中心的合成场景访谈。真实业务日志、制度文件和现场观察记录需要后续补充核验。

## MVP 运行

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

在浏览器打开 `http://127.0.0.1:8000/`。页面提供登录框：可注册「只读读者」或「运营」账号，也可选择游客只读体验。模型解释由浏览器调用 WorkBuddy 免密钥云服务完成，后端不再调用本机 Ollama；`config.yaml` 中的 `ollama.model` 仅保留为展示用模型标签。

健康检查：

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

规则核验（公开只读演示无需开发 token）：

```powershell
$body = @{ coupon_code = 'S8-20'; question = '这张优惠券适用条件是什么？' } | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/api/v1/rights/check -Method Post -ContentType 'application/json' -Body $body
```

自测：

```powershell
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -p "test_*.py" -v
```

需要验证运行中的 HTTP 服务时，再启动服务并执行：

```powershell
python tests/verify_mvp.py
```

容器部署：

```powershell
docker build -t retail-membership-agent .
docker run --rm -p 8000:8000 -v ${PWD}/config.yaml:/app/config.yaml retail-membership-agent
```

公开演示链接：https://membership-rights-demo.app.workbuddy.host/?sharecode=N72S67SCCA

## 角色与权限

- 游客：只读查询。
- 只读读者（自助注册）：权益核验、知识库、知识图谱、Harness 评测台。
- 运营（自助注册）：在只读读者基础上可增删改知识库；不能恢复种子、创建人工接手或查看审计。
- 管理员：仅使用固定演示账号，不开放自助注册。

账号仅保存在运行环境的 SQLite 中，口令以加盐 PBKDF2 哈希存储；会话签名密钥在进程启动时生成，不写入仓库。仓库不包含任何开发 token 或明文口令。

## 已知边界

- 当前规则来自训练用合成资料，不能用于真实交易或真实会员承诺。
- 检索采用简单关键词匹配，不是完整向量 RAG；规则时效与门店范围仍需接入权威业务数据核验。
- 模型生成内容只用于解释，退款、积分、改价、发券等操作不由智能体执行。
- 测试结果与已归档贡献截图的用途和限制见 `docs/测试工具使用报告.md`、`docs/evidence/PR与Issue证据说明.md`。

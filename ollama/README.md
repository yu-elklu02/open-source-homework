# Ollama 本地大模型对话记录

## 实验信息

- 运行方式：Windows PowerShell 中使用 Ollama 命令行。
- 本地模型：`qwen2:1.5b`。
- 启动命令：`ollama run qwen2:1.5b`。
- 对话内容：向模型问候，并询问它是什么模型；截图记录了终端中的提问和回答。

## 截图

![Ollama 使用 qwen2:1.5b 的本地对话](ollama-qwen2-1.5b-chat.png)

截图为本机 Ollama 命令行会话。模型回答中的自我介绍属于模型生成内容；模型身份以本地运行命令和 Ollama 模型标签 `qwen2:1.5b` 为准。

## 复现步骤

1. 安装并启动 Ollama。
2. 在 PowerShell 执行 `ollama list`，确认本地存在 `qwen2:1.5b`。
3. 执行 `ollama run qwen2:1.5b`。
4. 在 `>>>` 提示符后输入问题即可对话；输入 `/bye` 退出会话。

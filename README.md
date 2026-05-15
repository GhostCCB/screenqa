# ScreenQA - 截图答题助手

macOS 桌面端智能答题工具，截图 → OCR/视觉识别 → LLM 推理 → 答案输出，一站式完成。

## 功能

- 区域截图，系统原生交互选区
- 支持文本模型（OCR → 文字 → LLM）和视觉模型（截图直传 VL）两种推理链路
- 四模型切换：DeepSeek V4 Pro / Flash（文本），Qwen VL 32B / 8B（视觉）
- 批量模式：连续截多道题，统一提交分析
- 选中删除、清空列表、模型运行时切换

## 安装与运行

```bash
# 1. 编译 OCR 模块
swiftc -o ~/screenqa/ocr ~/screenqa/ocr.swift

# 2. 配置 API Key（二选一）
echo "your-api-key" > ~/screenqa/apikey
# 或
export SCREENQA_API_KEY="your-api-key"

# 3. 启动（需 Homebrew Python 3.14+）
/opt/homebrew/bin/python3.14 ~/screenqa/main.py
```

## 技术栈

Python · tkinter · LLM API 集成 · 多模态模型 · Prompt Engineering · Apple Vision (OCR) · Swift

## License

MIT

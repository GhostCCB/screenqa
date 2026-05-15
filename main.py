import base64
import json
import re
import subprocess
import threading
import tkinter as tk
import urllib.request
from pathlib import Path
from tkinter import ttk, scrolledtext

SCREENQA_DIR = Path.home() / "screenqa"
OCR_BIN = SCREENQA_DIR / "ocr"

API_KEY = ""
API_BASE = "https://api.siliconflow.cn/v1/chat/completions"


def _load_config():
    """Read API key from environment variable or config file."""
    import os
    key = os.environ.get("SCREENQA_API_KEY", "")
    if key:
        return key
    config_file = SCREENQA_DIR / "apikey"
    if config_file.exists():
        key = config_file.read_text().strip()
        if key:
            return key
    return None

# ── Text model prompts (OCR → text → LLM) ──────────────────────
TEXT_SINGLE_PROMPT = (
    "以下是从截图OCR识别出的文字，其中包含题目。"
    "请识别出所有题目，给出每道题的正确答案和简短解析。"
    "格式要求：不要使用Markdown符号（# ** `等）。"
    "数学公式和特殊符号请直接使用Unicode字符（如 × ÷ ∫ ∑ √ ∞ α β θ π ≈ ≤ ≥ 等）。"
    "纯文本输出，用中文回答。\n\n"
    "{text}"
)

TEXT_BATCH_PROMPT = (
    "以下是从多张截图中OCR识别出的题目，请逐一识别所有题目，"
    "给出每道题的正确答案和简短解析。"
    "格式要求：不要使用Markdown符号（# ** `等）。"
    "数学公式和特殊符号请直接使用Unicode字符（如 × ÷ ∫ ∑ √ ∞ α β θ π ≈ ≤ ≥ 等）。"
    "纯文本输出，用中文回答。\n\n"
    "{text}"
)

# ── Vision model prompts (image directly → VL model) ──────────
VISION_SINGLE_PROMPT = (
    "请识别这张截图中的所有题目，给出每道题的正确答案和简短解析。"
    "格式要求：不要使用Markdown符号（# ** `等）。"
    "数学公式和特殊符号请直接使用Unicode字符（如 × ÷ ∫ ∑ √ ∞ α β θ π ≈ ≤ ≥ 等）。"
    "纯文本输出，用中文回答。"
)

VISION_BATCH_PROMPT = (
    "以下多张截图包含题目，请逐一识别所有题目，"
    "给出每道题的正确答案和简短解析。"
    "格式要求：不要使用Markdown符号（# ** `等）。"
    "数学公式和特殊符号请直接使用Unicode字符（如 × ÷ ∫ ∑ √ ∞ α β θ π ≈ ≤ ≥ 等）。"
    "纯文本输出，用中文回答。"
)

# Model definitions
MODELS = {
    "DeepSeek-V4-Pro (深度·文本)":  {"type": "text",  "model": "deepseek-v4-pro",  "timeout": 120},
    "DeepSeek-V4-Flash (极速·文本)": {"type": "text",  "model": "deepseek-v4-flash", "timeout": 90},
    "Qwen-VL-32B (深度·视觉)":     {"type": "vision", "model": "Qwen/Qwen3-VL-32B-Instruct", "timeout": 150},
    "Qwen-VL-8B (极速·视觉)":      {"type": "vision", "model": "Qwen/Qwen3-VL-8B-Instruct",  "timeout": 90},
}


def _clean_markdown(text: str) -> str:
    """Safely remove markdown artifacts. Preserves math/scientific notation."""
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)

    def _unbold(m):
        inner = m.group(1)
        if re.search(r"[一-鿿\w]", inner):
            return inner
        return m.group(0)
    text = re.sub(r"\*\*(.+?)\*\*", _unbold, text)

    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"^[-*_]{3,}\s*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _encode_image(path: Path) -> str:
    """Read image file and return base64 data URI."""
    data = path.read_bytes()
    return f"data:image/png;base64,{base64.b64encode(data).decode()}"


def _call_vision_api(model: str, prompt: str, images: list[Path], timeout: int) -> str:
    """Call SiliconFlow vision API with images and text prompt."""
    content = []
    for img in images:
        content.append({
            "type": "image_url",
            "image_url": {"url": _encode_image(img)},
        })
    content.append({"type": "text", "text": prompt})

    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": 4096,
    }).encode()

    req = urllib.request.Request(API_BASE, data=body)
    req.add_header("Authorization", f"Bearer {_load_config() or API_KEY}")
    req.add_header("Content-Type", "application/json")

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read())
            return data["choices"][0]["message"]["content"].strip()
    except Exception as e:
        return f"视觉模型调用出错: {e}"


class ScreenQA:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("截图答题")
        self.root.resizable(True, True)
        self.root.minsize(420, 450)

        self.root.attributes("-topmost", True)
        self.root.configure(padx=8, pady=8)

        self.batch_mode = tk.BooleanVar(value=False)
        self.model_var = tk.StringVar(value="DeepSeek-V4-Pro (深度·文本)")
        self.screenshots: list[Path] = []
        self._shot_seq = 0
        self.analyzing = False

        self.status_var = tk.StringVar(value="就绪 — 点击按钮后框选题目区域")

        self._build_ui()
        self._position_window()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _on_close(self):
        subprocess.Popen(
            ["sh", "-c",
             "sleep 2; osascript -e 'tell app \"Terminal\" to close"
             " (first window whose tabs contains"
             " (first tab whose custom title is \"截图答题\"))'"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.root.destroy()

    # ── UI construction ──────────────────────────────────────────

    def _build_ui(self):
        ttk.Label(
            self.root,
            text="截图答题助手",
            font=("PingFang SC", 18, "bold"),
        ).pack(pady=(5, 2))

        # Top bar: batch mode + model selector
        top_bar = ttk.Frame(self.root)
        top_bar.pack(fill="x", pady=2)

        self.batch_cb = ttk.Checkbutton(
            top_bar,
            text="批量模式",
            variable=self.batch_mode,
            command=self._on_batch_toggle,
        )
        self.batch_cb.pack(side="left", padx=(0, 12))

        ttk.Label(top_bar, text="模型:", font=("PingFang SC", 11)).pack(side="left")
        self.model_combo = ttk.Combobox(
            top_bar,
            textvariable=self.model_var,
            values=list(MODELS.keys()),
            state="readonly",
            width=28,
        )
        self.model_combo.current(0)
        self.model_combo.pack(side="left", padx=4)

        # Buttons frame
        btn_frame = ttk.Frame(self.root)
        btn_frame.pack(pady=6)

        self.capture_btn = ttk.Button(
            btn_frame,
            text="截图答题",
            command=self._capture,
        )
        self.capture_btn.pack(side="left", padx=4)

        self.submit_btn = ttk.Button(
            btn_frame,
            text="提交分析",
            command=self._submit_batch,
        )

        self.delete_btn = ttk.Button(
            btn_frame,
            text="删除",
            command=self._delete_selected,
        )

        self.clear_btn = ttk.Button(
            btn_frame,
            text="清空",
            command=self._clear_batch,
        )

        # Screenshot list (batch mode)
        list_frame = ttk.Frame(self.root)
        list_frame.pack(fill="x", padx=5)

        self.list_label = ttk.Label(
            list_frame,
            text="已截取: 0 张",
            font=("PingFang SC", 11),
        )
        self.list_label.pack(anchor="w")

        self.shot_listbox = tk.Listbox(
            list_frame,
            height=4,
            font=("PingFang SC", 11),
            selectmode=tk.EXTENDED,
        )
        self.shot_listbox.pack(fill="x", pady=(2, 2))

        ttk.Separator(self.root, orient="horizontal").pack(fill="x", padx=5, pady=2)

        # Answer display
        self.answer_text = scrolledtext.ScrolledText(
            self.root,
            wrap=tk.WORD,
            font=("PingFang SC", 13),
            padx=10,
            pady=10,
            spacing2=4,
            spacing3=4,
        )
        self.answer_text.pack(fill="both", expand=True, padx=5, pady=(5, 0))

        # Status bar
        status_frame = ttk.Frame(self.root)
        status_frame.pack(fill="x", side="bottom", pady=(5, 0))
        ttk.Label(
            status_frame,
            textvariable=self.status_var,
            anchor="w",
            font=("PingFang SC", 11),
        ).pack(fill="x")

    def _position_window(self):
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = 480
        h = 600
        x = sw - w - 30
        y = sh - h - 40
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    # ── UI state helpers ─────────────────────────────────────────

    def _on_batch_toggle(self):
        if self.batch_mode.get():
            self.capture_btn.config(text="截图")
            self.submit_btn.pack(side="left", padx=4)
            self.delete_btn.pack(side="left", padx=4)
            self.clear_btn.pack(side="left", padx=4)
            self.list_label.pack(anchor="w")
            self.shot_listbox.pack(fill="x", pady=(2, 2))
        else:
            self.capture_btn.config(text="截图答题")
            self.submit_btn.pack_forget()
            self.delete_btn.pack_forget()
            self.clear_btn.pack_forget()
            self._clear_batch()
            self.list_label.pack_forget()
            self.shot_listbox.pack_forget()

    def _set_buttons_state(self, enabled):
        state = tk.NORMAL if enabled else tk.DISABLED
        self.capture_btn.config(state=state)
        if self.batch_mode.get():
            self.submit_btn.config(state=state)
            self.delete_btn.config(state=state)
            self.clear_btn.config(state=state)

    # ── Screenshot capture ───────────────────────────────────────

    def _capture(self):
        if self.analyzing:
            return
        self.root.withdraw()
        self.root.update()
        self.root.after(200, self._do_capture)

    def _do_capture(self):
        self._shot_seq += 1
        fname = f"latest_{self._shot_seq}.png"
        path = SCREENQA_DIR / fname

        result = subprocess.run(
            ["screencapture", "-i", str(path)],
            capture_output=True,
        )

        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

        if result.returncode != 0 or not path.exists():
            if path.exists():
                path.unlink()
            self._shot_seq -= 1
            self.status_var.set("已取消截图")
            return

        self.screenshots.append(path)
        self.shot_listbox.insert(tk.END, f"  {len(self.screenshots)}. {fname}")
        self.shot_listbox.see(tk.END)
        self.list_label.config(text=f"已截取: {len(self.screenshots)} 张")

        if self.batch_mode.get():
            self.status_var.set(f"已截取 {len(self.screenshots)} 张 — 继续截图或点提交分析")
        else:
            self.status_var.set("分析中...")
            self._set_buttons_state(False)
            self.answer_text.delete("1.0", tk.END)
            self.answer_text.insert(tk.END, "分析中...")
            thread = threading.Thread(target=self._analyze_single, args=(path,))
            thread.daemon = True
            thread.start()

    # ── Clear batch ──────────────────────────────────────────────

    def _clear_batch(self):
        for p in self.screenshots:
            if p.exists():
                p.unlink()
        self.screenshots.clear()
        self._shot_seq = 0
        self.shot_listbox.delete(0, tk.END)
        self.list_label.config(text="已截取: 0 张")

    def _delete_selected(self):
        selected = self.shot_listbox.curselection()
        if not selected:
            self.status_var.set("请先在列表中点击要删除的截图")
            return
        for idx in reversed(selected):
            p = self.screenshots[idx]
            if p.exists():
                p.unlink()
            del self.screenshots[idx]
            self.shot_listbox.delete(idx)
        self._refresh_list_display()

    def _refresh_list_display(self):
        self.shot_listbox.delete(0, tk.END)
        for i, p in enumerate(self.screenshots, 1):
            self.shot_listbox.insert(tk.END, f"  {i}. {p.name}")
        self.list_label.config(text=f"已截取: {len(self.screenshots)} 张")
        self.status_var.set(f"已截取 {len(self.screenshots)} 张 — 继续截图或点提交分析")

    # ── Single analysis ──────────────────────────────────────────

    def _ocr_image(self, path):
        result = subprocess.run(
            [str(OCR_BIN), str(path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip())
        return result.stdout.strip()

    def _analyze_single(self, path):
        cfg = MODELS[self.model_var.get()]

        if cfg["type"] == "vision":
            self.root.after(0, self.status_var.set, f"分析中 ({cfg['model']})...")
            output = _call_vision_api(cfg["model"], VISION_SINGLE_PROMPT, [path], cfg["timeout"])
            self.root.after(0, self._update_answer, _clean_markdown(output))
            self.root.after(0, self._set_buttons_state, True)
            self.root.after(0, setattr, self, "analyzing", False)
            return

        # Text mode: OCR → claude CLI
        try:
            ocr_text = self._ocr_image(path)
        except Exception as e:
            self.root.after(0, self._update_answer, f"OCR 识别出错: {e}")
            self.root.after(0, self._set_buttons_state, True)
            return

        if not ocr_text:
            self.root.after(0, self._update_answer, "OCR 未识别到文字，请重试")
            self.root.after(0, self._set_buttons_state, True)
            return

        self._call_claude(TEXT_SINGLE_PROMPT.format(text=ocr_text))

    # ── Batch submission ─────────────────────────────────────────

    def _submit_batch(self):
        if self.analyzing or not self.screenshots:
            self.status_var.set("没有待分析的截图")
            return

        self.analyzing = True
        self._set_buttons_state(False)
        self.status_var.set("批量分析中...")
        self.answer_text.delete("1.0", tk.END)
        self.answer_text.insert(tk.END, "批量分析中...")

        thread = threading.Thread(target=self._analyze_batch)
        thread.daemon = True
        thread.start()

    def _analyze_batch(self):
        cfg = MODELS[self.model_var.get()]

        if cfg["type"] == "vision":
            self.root.after(0, self.status_var.set, f"批量分析中 ({cfg['model']})...")
            output = _call_vision_api(cfg["model"], VISION_BATCH_PROMPT, self.screenshots, cfg["timeout"])
            self.root.after(0, self._update_answer, _clean_markdown(output))
            self.root.after(0, self._set_buttons_state, True)
            self.root.after(0, setattr, self, "analyzing", False)
            self.root.after(0, self._clear_batch)
            return

        # Text mode: OCR each → claude CLI
        all_text_parts = []
        for i, path in enumerate(self.screenshots, 1):
            try:
                ocr_text = self._ocr_image(path)
            except Exception as e:
                all_text_parts.append(f"--- 第{i}张 OCR错误: {e} ---")
                continue
            if ocr_text:
                all_text_parts.append(f"--- 第{i}张 ---\n{ocr_text}")
            else:
                all_text_parts.append(f"--- 第{i}张: (未识别到文字) ---")

        combined = "\n\n".join(all_text_parts)
        if not combined.strip():
            self.root.after(0, self._update_answer, "所有截图均未识别到文字")
            self.root.after(0, self._set_buttons_state, True)
            self.root.after(0, setattr, self, "analyzing", False)
            return

        self._call_claude(TEXT_BATCH_PROMPT.format(text=combined))

    # ── Claude CLI invocation (text mode) ────────────────────────

    def _call_claude(self, prompt):
        cfg = MODELS[self.model_var.get()]
        self.root.after(0, self.status_var.set, f"分析中 ({cfg['model']})...")
        cmd = ["claude", "-p"]
        if "flash" in cfg["model"]:
            cmd += ["--model", cfg["model"]]
        cmd.append(prompt)

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=cfg["timeout"],
            )
            if result.returncode == 0:
                output = result.stdout.strip() or "(未返回内容)"
            else:
                err_msg = result.stderr.strip() or result.stdout.strip() or f"退出码 {result.returncode}"
                output = f"分析出错:\n{err_msg}"
        except subprocess.TimeoutExpired:
            output = "分析超时，请重试"
        except FileNotFoundError:
            output = "未找到 claude 命令，请确认已安装 Claude Code"
        except Exception as e:
            output = f"出错: {e}"

        self.root.after(0, self._update_answer, _clean_markdown(output))
        self.root.after(0, self._set_buttons_state, True)
        self.root.after(0, setattr, self, "analyzing", False)
        self.root.after(0, self._clear_batch)

    def _update_answer(self, text):
        self.answer_text.delete("1.0", tk.END)
        self.answer_text.insert(tk.END, text)
        self.status_var.set("就绪 — 点击按钮后框选题目区域")

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    ScreenQA().run()

"""QQ 语音识别：本地识别语音消息转文字（需配置本机 ASR 工具，识别失败如实退回占位）"""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time

PLUGIN_KIND = "runtime"
KIND = "runtime"

CACHE_TTL_SEC = 120
MAX_CHARS = 500
TIMEOUT_SEC = 60


def _asr_command():
    return str(os.environ.get("QQ_VOICE_ASR_COMMAND") or "").strip()


def _asr_model():
    return str(os.environ.get("QQ_VOICE_ASR_MODEL") or "").strip()


def _ffmpeg():
    return os.environ.get("QQ_VOICE_FFMPEG") or shutil.which("ffmpeg") or ""


def _cache_dir():
    d = os.environ.get("QQ_VOICE_CACHE_DIR") or os.path.join(os.getcwd(), "qq-voice-cache")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def _key_of(data):
    return hashlib.sha1(data[:65536]).hexdigest()


def _to_wav(src_bytes, suffix=".amr"):
    ff = _ffmpeg()
    if not ff:
        return None, "未找到 ffmpeg，无法把语音转成 16kHz 单声道 WAV"
    with tempfile.TemporaryDirectory(prefix="qqvoice_") as td:
        inp = os.path.join(td, "in" + suffix)
        out = os.path.join(td, "out.wav")
        with open(inp, "wb") as f:
            f.write(src_bytes)
        try:
            subprocess.run(
                [ff, "-y", "-loglevel", "error", "-i", inp, "-ar", "16000", "-ac", "1", out],
                timeout=20, check=True,
            )
            with open(out, "rb") as f:
                return f.read(), ""
        except Exception as e:
            return None, "ffmpeg 转码失败：%s" % e


def transcribe_bytes(data, suffix=".amr"):
    """把语音字节流本地识别成文字；返回 {"ok", "text", "reason", "cached"}"""
    if not data:
        return {"ok": False, "text": "", "reason": "音频为空"}
    key = _key_of(data)
    cf = os.path.join(_cache_dir(), key + ".txt")
    try:
        if os.path.isfile(cf) and time.time() - os.path.getmtime(cf) < CACHE_TTL_SEC:
            with open(cf, "r", encoding="utf-8") as f:
                return {"ok": True, "text": f.read().strip()[:MAX_CHARS], "cached": True}
    except Exception:
        pass

    cmd_tpl = _asr_command()
    if not cmd_tpl:
        return {
            "ok": False, "text": "",
            "reason": "未配置本地语音识别工具（设置环境变量 QQ_VOICE_ASR_COMMAND，命令需包含 {in} 与 {out}）",
        }
    wav, err = _to_wav(data, suffix)
    if err:
        return {"ok": False, "text": "", "reason": err}
    with tempfile.TemporaryDirectory(prefix="qqasr_") as td:
        inp = os.path.join(td, "in.wav")
        out = os.path.join(td, "out.txt")
        with open(inp, "wb") as f:
            f.write(wav)
        cmd = cmd_tpl.replace("{in}", inp).replace("{out}", out)
        try:
            subprocess.run(cmd, shell=True, timeout=TIMEOUT_SEC, check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if not os.path.isfile(out):
                return {"ok": False, "text": "", "reason": "识别命令没有输出文本文件"}
            with open(out, "r", encoding="utf-8", errors="replace") as f:
                text = f.read().strip()[:MAX_CHARS]
        except Exception as e:
            return {"ok": False, "text": "", "reason": "本地语音识别失败：%s" % e}
    if text:
        try:
            with open(cf, "w", encoding="utf-8") as f:
                f.write(text)
        except Exception:
            pass
    return {"ok": True, "text": text, "cached": False}


def on_load(bot, config=None):
    """运行插件加载：检查本地识别工具是否就绪，不阻塞启动。"""
    cmd = _asr_command()
    ff = _ffmpeg()
    if cmd and ff:
        print("[qq_voice_listen] 本地语音识别就绪（ffmpeg + 自定义 ASR 命令）")
    elif cmd:
        print("[qq_voice_listen] 已配置 ASR 命令，但未找到 ffmpeg")
    else:
        print("[qq_voice_listen] 未配置 ASR 命令，语音消息将保持 [语音] 占位")


async def on_message(message, text, group_id, sender, is_group):
    """运行钩子：若传入消息里带已转写的文本或本地语音文件路径，整理为 [语音转文字] 说明。"""
    # 遵循「不假装听懂」：本钩子只在有明确转写结果时补一条提示，不伪造识别内容。
    t = str(text or "")
    if "[语音转文字]" in t:
        return
    voice_path = str(getattr(message, "voice_path", "") or "")
    if voice_path and os.path.isfile(voice_path):
        try:
            with open(voice_path, "rb") as f:
                data = f.read()
            r = transcribe_bytes(data, os.path.splitext(voice_path)[1] or ".amr")
            if r.get("ok") and r.get("text"):
                # 通过上下文字段记录转写结果，供宿主流程取用（不擅自发消息）
                try:
                    setattr(message, "voice_transcript", r["text"])
                except Exception:
                    pass
        except Exception:
            pass

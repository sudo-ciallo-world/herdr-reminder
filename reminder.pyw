"""herdr 批量完成提醒（独立于 Port Dashboard）。

规则：某个 agent 从"工作中"变成"完成/等待操作"就记下来（被别的 agent 派出的子会话不算）；
攒够 2 个（完成或等待操作均可）、此刻没有 agent 在工作、距上次提醒超过 10 分钟
→ 随机放一条语音 + herdr 弹窗（标题=台词，正文=任务名）+ 抖窗口 + 写 alerts.json 给手机推送。
抖的时候窗口上贴「按住后退侧键」小卡（侧键脚本画）；他按住跳走就停抖。人在电脑前拖满 3 分钟抖得更厉害。

用法：pythonw reminder.pyw          常驻
      python  reminder.pyw --test   立刻触发一次提醒后退出（验收用）
"""
import json
import os
import random
import sys
import time
import uuid
import winsound
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import herdr_pipe  # noqa: E402
import window_alert  # noqa: E402

SOUND_DIR = Path(r"C:\Users\user\Downloads\meme-calculate-pnl-master\meme-calculate-pnl-master\pomodoro\sounds\任务结束播放")
RUNTIME = HERE / "runtime"
LOG = RUNTIME / "reminder.log"
FEED = RUNTIME / "alerts.json"
PID = RUNTIME / "reminder.pid"

POLL_SECONDS = 5
COOLDOWN_SECONDS = 600
MIN_PENDING = 2
BUSY = {"working", "unknown"}
FINISHED = {"done", "blocked"}


def log(message):
    try:
        RUNTIME.mkdir(exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 1_000_000:
            LOG.replace(LOG.with_suffix(".log.old"))
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(message) + "\n")
    except OSError:
        pass


def write_feed(entry):
    try:
        rows = json.loads(FEED.read_text(encoding="utf-8")) if FEED.exists() else []
    except (OSError, ValueError):
        rows = []
    rows = (rows + [entry])[-20:]
    tmp = FEED.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FEED)


def fire(titles):
    sounds = sorted(SOUND_DIR.glob("*.wav"))
    wav = random.choice(sounds) if sounds else None
    line = wav.stem.split("=", 1)[-1].strip() if wav else "Herdr 任务完成"
    body = "、".join(titles[:3]) + (f" 等 {len(titles)} 个" if len(titles) > 3 else "")
    if wav:
        try:
            winsound.PlaySound(str(wav), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except RuntimeError as exc:
            log(f"play failed: {exc}")
    attention = window_alert.start_attention({"ui_alert": True, "ui_alert_amplitude": 14}, log=log)
    # 人已经在 Herdr 里就不晃，侧键那句写进同一个弹窗，不另外摆东西
    here = attention.get("attention") == "already_focused"
    try:
        herdr_pipe.call("notification.show", {
            "title": line, "body": f"按住后退侧键 → 下一个 | {body}" if here else body, "sound": "none"})
    except Exception as exc:  # noqa: BLE001
        log(f"herdr popup failed: {exc}")
    try:
        write_feed({"id": uuid.uuid4().hex, "at_epoch": time.time(), "title": line, "body": body})
    except (OSError, ValueError, TypeError) as exc:
        # Desktop delivery already happened. Replaying the batch would repeat it every tick.
        log(f"phone feed failed: {type(exc).__name__}")
    log(f"ALERT {line} | {body} | sound={wav.name if wav else '-'} | window={attention.get('attention') or attention.get('error')}")


def single_instance():
    import win32api
    import win32event
    import winerror
    handle = win32event.CreateMutex(None, False, "Local\\herdr-reminder")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        return None
    return handle


def effective_status(agent):
    """父会话派出的子会话还在跑（停车监听器写的 token child_running）时，父会话按运行中算：
    子会话跑完、整组都停下来才算完成。"""
    status = agent.get("agent_status")
    tokens = agent.get("tokens") or {}
    agy = agent.get("agent") == "agy"
    if agy and tokens.get("agy_db_state") == "idle" and status in ("working", "unknown"):
        status = "idle"
    if (tokens.get("session_parked") != "true" and status in ("idle", "done", "unknown")
            and (tokens.get("child_running") or tokens.get("bg_running") == "true"
                 or (agy and tokens.get("agy_db_state") == "working"))):
        return "working"
    return status


def _identity(a):
    session = a.get("agent_session") or {}
    return (a.get("pane_id"), a.get("terminal_id"), session.get("value") if isinstance(session, dict) else None)


def run():
    mutex = single_instance()
    if mutex is None:
        log("another instance is running; exit")
        return
    PID.write_text(str(os.getpid()))
    window_alert.listen_for_ack()
    log(f"started pid={os.getpid()} policy=done-or-blocked skip=spawned_by min_pending={MIN_PENDING} cooldown={COOLDOWN_SECONDS}")
    previous = {}     # pane + terminal + session -> 上一轮状态
    pending = {}      # 同一会话的任务标题
    last_alert = 0.0
    failures = 0
    while True:
        try:
            agents = herdr_pipe.call("agent.list").get("agents", [])
            if failures:
                log(f"herdr reachable again after {failures} failures")
            failures = 0
        except Exception as exc:  # noqa: BLE001
            failures += 1
            if failures in (1, 10) or failures % 100 == 0:
                log(f"agent.list failed x{failures}: {exc}")
            time.sleep(min(60, POLL_SECONDS * failures))
            continue
        # 别的 agent 派出的子会话（Herdr token spawned_by）只算父会话的一部分：
        # 不计入完成数，也不算"有人在忙"。
        agents = [a for a in agents if not (a.get("tokens") or {}).get("spawned_by")]
        try:
            status = {_identity(a): effective_status(a) for a in agents if a.get("pane_id")}
            for a in agents:
                pane, now = _identity(a), effective_status(a)
                finished = now in FINISHED or (
                    now == "idle" and a.get("agent") == "agy"
                    and (a.get("tokens") or {}).get("agy_db_state") == "idle")
                if finished and previous.get(pane) in BUSY:
                    pending[pane] = a.get("title") or a.get("display_agent") or a.get("agent") or pane[0]
                elif not finished:
                    pending.pop(pane, None)
            for pane in [p for p in pending if p not in status]:
                pending.pop(pane)
            previous = status
            busy = any(s in BUSY for s in status.values())
            if (len(pending) >= MIN_PENDING and not busy
                    and time.time() - last_alert >= COOLDOWN_SECONDS):
                fire(list(pending.values()))
                pending.clear()
                last_alert = time.time()
        except Exception as exc:  # noqa: BLE001
            log(f"loop error: {exc!r}")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    if "--test" in sys.argv:
        fire(["测试任务 A", "测试任务 B"])
        time.sleep(3)  # 让异步语音和抖动线程跑一会
    else:
        run()

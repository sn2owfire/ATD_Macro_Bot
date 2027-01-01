import asyncio
import csv
import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands

BOT_VERSION = "v1.7"
SUPPORT_URL = "https://discord.gg/hzxJ7DKscx"
DEFAULT_UPDATE_URL = "https://raw.githubusercontent.com/sn2owfire/ATD_Macro_Bot/refs/heads/main/AetherTD_DiscordBot/AetherTD_DiscordBot/bot.py"
SINGLE_INSTANCE_PORT = 47621

# 버전별 업데이트 로그 (업데이트 완료 후 첫 부팅 시 자동 전송 & /업데이트로그 조회)
CHANGELOG: dict[str, list[str]] = {
    "v1.7": [
        "다운그레이드·동일 버전 덮어쓰기 차단: 실행 중 버전·디스크 파일 버전보다 원격 버전이 같거나 낮으면 교체 거절",
        "`/업데이트로그` 명령어 추가: 현재 버전 및 이전 버전 변경 내역 조회",
        "최적화: `app_icon.png` 메모리 캐시(변경 시에만 재읽기)로 디스크 I/O·해시 연산 제거",
        "최적화: `/자동업데이트`·`/정기보고` 주기 변경이 대기 끝까지 안 기다리고 즉시 반영되도록 개선",
        "정리: `Theme.Lime` 주석 표기를 `Theme.Accent`로 정리",
    ],
    "v1.6": [
        "중복 실행 자동 방지: 로컬 포트 락으로 `bot.py` 2중 실행 원천 차단",
        "가상 데스크톱 제어 추가: `/가상데스크톱켜기`, `/가상데스크톱닫기`, `/가상세션확인`",
        "자동 알림 푸시 추가: `/알림설정` (승패 변화, 오프라인 최초 1회, 온라인 복구, 버전/데이터 불일치)",
        "정기 리포트 추가: `/정기보고` (지정 분마다 상태 + 스샷 자동 전송)",
        "다중 계정 전환 추가: `/계정전환` (재시작 없이 제어 대상 변경)",
        "시스템 상태 추가: `/시스템상태` (앱/Roblox PID·RAM, 디스크 여유 공간)",
        "위험 명령 확인 버튼 추가: `/앱종료`, `/로블록스종료` 실행 전 `확인 / 취소`",
        "자동 업데이트 캐시 우회: GitHub API 우선 조회",
    ],
    "v1.5": [
        "UI 정리: 필요할 때만 `실행 시간`·`전적 (승 / 패 / 판수)` 표시",
        "자동 업데이트 및 업데이트 로그 자동 전송 추가 (`/자동업데이트`, `/알림채널지정`)",
        "명령어 추가: `/도움말`, `/롤백`, `/설정확인`, `/계정목록`, `/로그검색`, `/전적`",
        "썸네일 캐시 개선: `app_icon.png` 해시 기반 파일명 사용",
    ],
}

# AetherTD Studio v8.7 Theme 색상과 동일하게 통일
ACCENT_COLOR = 0x9D7CEF  # Theme.Accent
ERROR_COLOR = 0xF47067   # Theme.Red
WARN_COLOR = 0xE3B341    # Theme.Gold

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
STATE_PATH = BASE_DIR / "bot_state.json"
BOT_FILE = Path(__file__).resolve()
DOTNET_EPOCH_TICKS = 621355968000000000

CMD_LOCK = asyncio.Lock()
_LOCK_SOCKET: Optional[socket.socket] = None
_ICON_CACHE: dict[str, object] = {"path": "", "mtime": 0.0, "bytes": b"", "fname": ""}


def acquire_single_instance_lock(retries: int = 8, delay: float = 0.5) -> bool:
    """로컬 TCP 포트 바인딩으로 중복 실행 방지 (재시작 시 포트 해제 대기 포함)."""
    global _LOCK_SOCKET
    for _ in range(retries):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", SINGLE_INSTANCE_PORT))
            s.listen(1)
            _LOCK_SOCKET = s
            return True
        except OSError:
            try:
                s.close()
            except OSError:
                pass
            time.sleep(delay)
    return False


def release_single_instance_lock() -> None:
    global _LOCK_SOCKET
    if _LOCK_SOCKET is not None:
        try:
            _LOCK_SOCKET.close()
        except OSError:
            pass
        _LOCK_SOCKET = None


def dotnet_utc_ticks() -> int:
    return int(time.time() * 10_000_000) + DOTNET_EPOCH_TICKS


def ticks_to_age_sec(ticks: int) -> float:
    unix_sec = (ticks - DOTNET_EPOCH_TICKS) / 10_000_000.0
    return max(0.0, time.time() - unix_sec)


def parse_version_tuple(ver: str) -> tuple[int, ...]:
    nums = [int(n) for n in re.findall(r"\d+", str(ver or ""))]
    return tuple(nums) if nums else (0,)


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        raise FileNotFoundError(
            "config.json 파일이 없습니다. 먼저 setup_bot.bat을 실행하고 토큰과 User ID를 입력하세요."
        )
    with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
        cfg = json.load(f)
    token = str(cfg.get("bot_token", "")).strip()
    if not token or "여기에" in token or token == "YOUR_BOT_TOKEN":
        raise ValueError("config.json의 bot_token에 실제 디스코드 봇 토큰을 입력하세요.")
    allowed_id = int(cfg.get("allowed_user_id", 0) or 0)
    if allowed_id <= 0:
        raise ValueError("config.json의 allowed_user_id에 본인 디스코드 숫자 ID를 입력하세요.")
    cfg["bot_token"] = token
    cfg["allowed_user_id"] = allowed_id
    cfg["bg_user"] = str(cfg.get("bg_user", "AetherBG")).strip() or "AetherBG"
    cfg["main_user"] = str(cfg.get("main_user", "")).strip() or os.environ.get("USERNAME", "")
    cfg["ipc_dir"] = str(
        cfg.get("ipc_dir", r"C:\ProgramData\AetherTD_Studio\background")
    ).strip()
    cfg["guild_id"] = int(cfg.get("guild_id", 0) or 0)
    cfg["update_url"] = str(cfg.get("update_url", DEFAULT_UPDATE_URL)).strip() or DEFAULT_UPDATE_URL
    cfg["notify_channel_id"] = int(cfg.get("notify_channel_id", 0) or 0)
    cfg["auto_update"] = bool(cfg.get("auto_update", False))
    cfg["auto_update_interval_min"] = max(2, min(1440, int(cfg.get("auto_update_interval_min", 10) or 10)))
    return cfg


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    for _ in range(3):
        try:
            os.replace(tmp, path)
            return
        except OSError:
            time.sleep(0.03)
    try:
        if path.exists():
            path.unlink()
        os.rename(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def read_text_shared(path: Path) -> str:
    if not path.exists():
        return ""
    for _ in range(3):
        try:
            with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
                return f.read()
        except OSError:
            time.sleep(0.03)
    return ""


def load_state() -> dict:
    default = {
        "last_version": BOT_VERSION,
        "notify_channel_id": 0,
        "auto_update": False,
        "auto_update_interval_min": 10,
        "pending_update": None,
        "bg_user_override": "",
        "alerts_enabled": False,
        "report_enabled": False,
        "report_interval_min": 60,
        "last_update_check": 0,
        "last_update_result": "아직 확인 안 함",
    }
    raw = read_text_shared(STATE_PATH)
    if not raw.strip():
        return default
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            default.update(data)
    except Exception:
        pass
    return default


def save_state(state: dict) -> None:
    try:
        atomic_write_text(STATE_PATH, json.dumps(state, ensure_ascii=False, indent=2))
    except Exception:
        pass


def extract_version(code: str) -> str:
    m = re.search(r'BOT_VERSION\s*=\s*["\']([^"\']+)["\']', code)
    return m.group(1).strip() if m else ""


def extract_changelog_for(code: str, version: str) -> list[str]:
    try:
        m = re.search(r"CHANGELOG\s*(?::[^=]+)?=\s*(\{.*?\n\})", code, re.S)
        if not m:
            return []
        ns: dict = {}
        exec(f"CL = {m.group(1)}", {"__builtins__": {}}, ns)
        cl = ns.get("CL", {})
        if isinstance(cl, dict) and isinstance(cl.get(version), list):
            return [str(x) for x in cl[version][:15]]
    except Exception:
        pass
    return []


def find_icon_path(status_info: Optional[dict] = None) -> Optional[Path]:
    appdata = os.environ.get("APPDATA", "")
    candidates = [
        BASE_DIR / "app_icon.png",
        BASE_DIR / "data" / "app_icon.png",
        Path(appdata) / "AetherTD_Studio" / "data" / "app_icon.png",
    ]
    if status_info and status_info.get("exe"):
        try:
            exe_dir = Path(status_info["exe"]).parent
            candidates.append(exe_dir / "data" / "app_icon.png")
        except Exception:
            pass
    for p in candidates:
        if p.exists():
            return p
    return None


def find_rdp_path() -> Optional[Path]:
    appdata = os.environ.get("APPDATA", "")
    userprofile = os.environ.get("USERPROFILE", "")
    candidates = [
        Path(appdata) / "AetherTD_Studio" / "AetherTD_Background.rdp",
        Path(userprofile) / "Desktop" / "AetherTD_Background.rdp",
        Path(userprofile) / "OneDrive" / "Desktop" / "AetherTD_Background.rdp",
        BASE_DIR / "AetherTD_Background.rdp",
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def make_icon_attachment(status_info: Optional[dict] = None) -> tuple[Optional[discord.File], Optional[str]]:
    """파일 mtime 기반 메모리 캐시 + 내용 해시 파일명으로 I/O 최소화 및 캐시 갱신 보장."""
    icon_p = find_icon_path(status_info)
    if icon_p is None:
        return None, None
    try:
        path_str = str(icon_p)
        mtime = icon_p.stat().st_mtime
        if (
            _ICON_CACHE["path"] != path_str
            or _ICON_CACHE["mtime"] != mtime
            or not _ICON_CACHE["bytes"]
        ):
            data = icon_p.read_bytes()
            h = hashlib.md5(data).hexdigest()[:8]
            _ICON_CACHE["path"] = path_str
            _ICON_CACHE["mtime"] = mtime
            _ICON_CACHE["bytes"] = data
            _ICON_CACHE["fname"] = f"app_icon_{h}.png"
        cached_bytes = _ICON_CACHE["bytes"]
        cached_fname = str(_ICON_CACHE["fname"])
        return discord.File(io.BytesIO(cached_bytes), filename=cached_fname), cached_fname  # type: ignore[arg-type]
    except Exception:
        return None, None


def parse_status(ipc_dir: Path, user: str) -> dict:
    p = ipc_dir / f"status_{user}.txt"
    raw = read_text_shared(p).strip()
    if not raw:
        return {"exists": False, "user": user, "online": False}
    parts = raw.split("|")
    if len(parts) < 8:
        return {"exists": False, "user": user, "online": False}
    try:
        ticks = int(parts[0])
    except ValueError:
        return {"exists": False, "user": user, "online": False}
    age = ticks_to_age_sec(ticks)
    return {
        "exists": True,
        "user": user,
        "age": age,
        "online": age <= 15.0,
        "running": parts[1] == "1",
        "paused": parts[2] == "1",
        "wave": parts[3],
        "wins": parts[4],
        "losses": parts[5],
        "placements": parts[6],
        "version": parts[7],
        "exe": parts[8] if len(parts) > 8 else "",
        "map": parts[9] if len(parts) > 9 else "-",
        "uptime": parts[10] if len(parts) > 10 else "00:00:00",
        "ram_mb": parts[11] if len(parts) > 11 else "-",
        "hash": parts[12] if len(parts) > 12 else "",
        "last_log": parts[13] if len(parts) > 13 else "",
        "res": parts[14] if len(parts) > 14 else "",
        "dpi": parts[15] if len(parts) > 15 else "",
    }


def parse_ack(ipc_dir: Path, user: str) -> Optional[dict]:
    p = ipc_dir / f"ack_{user}.txt"
    raw = read_text_shared(p).strip()
    if not raw:
        return None
    parts = raw.split("|")
    if len(parts) < 4:
        return None
    try:
        cmd_ticks = int(parts[0])
    except ValueError:
        return None
    return {
        "cmd_ticks": cmd_ticks,
        "cmd": parts[1],
        "ok": parts[2].upper() == "OK",
        "status": parts[2].upper(),
        "detail": parts[3],
    }


def send_remote_cmd(ipc_dir: Path, target_user: str, cmd: str, arg: str = "") -> int:
    cmd_file = ipc_dir / f"cmd_{target_user}.txt"
    sent_ticks = dotnet_utc_ticks()
    payload = f"{sent_ticks}|{cmd}|{arg}"
    atomic_write_text(cmd_file, payload)
    return sent_ticks


async def send_cmd_and_wait_ack(
    ipc_dir: Path,
    target_user: str,
    cmd: str,
    arg: str = "",
    wait_ack: bool = True,
    timeout_sec: float = 9.0,
) -> tuple[int, Optional[dict]]:
    async with CMD_LOCK:
        sent_ticks = send_remote_cmd(ipc_dir, target_user, cmd, arg)
        if not wait_ack:
            return sent_ticks, None
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            await asyncio.sleep(0.4)
            ack = parse_ack(ipc_dir, target_user)
            if ack and ack["cmd_ticks"] == sent_ticks:
                return sent_ticks, ack
        return sent_ticks, None


def format_ack_line(ack: Optional[dict], offline: bool = False) -> str:
    if ack is not None:
        tag = "ACK 완료" if ack["ok"] else "ACK 실패"
        return f"**응답:** `[{tag}]` {ack['cmd']} — {ack['detail']}"
    if offline:
        return "**응답:** 대상이 오프라인이라 대기열에 예약했습니다."
    return "**응답:** 시간 내 ACK 미수신 (명령은 전송됨)"


def make_aether_embed(
    title: str,
    body: str = "",
    color: int = ACCENT_COLOR,
    status_info: Optional[dict] = None,
    show_stats: bool = False,
    use_icon: bool = True,
) -> tuple[discord.Embed, Optional[discord.File]]:
    """웹후크(구) 스타일. 실행 시간/전적은 show_stats=True일 때만 표시."""
    unix_ts = int(time.time())
    lines = [f"> ## **[서포트 서버]({SUPPORT_URL})**"]
    if body:
        lines.append("")
        lines.append(body)

    if show_stats and status_info and status_info.get("exists"):
        uptime = status_info.get("uptime", "00:00:00") or "00:00:00"
        w = int(status_info["wins"]) if str(status_info.get("wins", "")).isdigit() else 0
        l = int(status_info["losses"]) if str(status_info.get("losses", "")).isdigit() else 0
        lines.append("")
        lines.append(f"**실행 시간:** {uptime}")
        lines.append(f"**전적 (승 / 패 / 판수):** {w} / {l} / {w + l}")

    lines.append("")
    lines.append(f"-# **AetherTD Macro • Bot {BOT_VERSION}**  •  <t:{unix_ts}:F>")

    embed = discord.Embed(
        title=title,
        description="\n".join(lines),
        color=color,
    )
    embed.set_author(name="AetherTD Macro")

    thumb_file = None
    if use_icon:
        thumb_file, thumb_name = make_icon_attachment(status_info)
        if thumb_name:
            embed.set_thumbnail(url=f"attachment://{thumb_name}")
    return embed, thumb_file


def probe_three_state(user: str) -> tuple[str, str, str]:
    sess = "확인 불가"
    app_on = "꺼짐"
    rbx_on = "꺼짐"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    user_low = user.strip().lower()

    try:
        q = subprocess.run(
            ["qwinsta"],
            capture_output=True,
            text=True,
            timeout=3,
            errors="replace",
            creationflags=creationflags,
        )
        out = q.stdout or ""
        sess = "로그오프/없음"
        for line in out.splitlines():
            if user_low and user_low in line.lower():
                low = line.lower()
                if "active" in low or "활성" in line:
                    sess = "Active(로그인됨)"
                elif "disc" in low or "끊" in line:
                    sess = "Disc(최소화/연결끊김)"
                else:
                    sess = "세션 있음"
                break
    except Exception:
        pass

    try:
        t = subprocess.run(
            ["tasklist", "/V", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            errors="replace",
            creationflags=creationflags,
        )
        reader = csv.reader(io.StringIO(t.stdout or ""))
        for row in reader:
            if len(row) < 7:
                continue
            img = row[0].strip().lower()
            proc_user = row[6].strip().lower()
            short_user = proc_user.split("\\")[-1] if "\\" in proc_user else proc_user
            if user_low and (short_user == user_low or proc_user.endswith(f"\\{user_low}")):
                if "aethertd_studio.exe" in img:
                    app_on = "실행 중"
                elif "robloxplayerbeta" in img:
                    rbx_on = "실행 중"
    except Exception:
        pass

    return sess, app_on, rbx_on


def collect_system_processes() -> list[tuple[str, str, str, str]]:
    found: list[tuple[str, str, str, str]] = []
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        t = subprocess.run(
            ["tasklist", "/V", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            errors="replace",
            creationflags=creationflags,
        )
        reader = csv.reader(io.StringIO(t.stdout or ""))
        for row in reader:
            if len(row) < 7:
                continue
            img = row[0].strip()
            low = img.lower()
            if any(k in low for k in ("aethertd_studio.exe", "robloxplayerbeta", "mstsc.exe")):
                found.append((img, row[1].strip(), row[4].strip(), row[6].strip()))
    except Exception:
        pass
    return found


def get_autos_dir() -> Path:
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / "AetherTD_Studio" / "autos"


def get_available_maps(status_info: Optional[dict] = None) -> list[str]:
    appdata = os.environ.get("APPDATA", "")
    dirs = [
        Path(appdata) / "AetherTD_Studio" / "data" / "maps",
        BASE_DIR / "data" / "maps",
    ]
    if status_info and status_info.get("exe"):
        try:
            dirs.append(Path(status_info["exe"]).parent / "data" / "maps")
        except Exception:
            pass
    maps: set[str] = set()
    for d in dirs:
        if d.exists():
            for p in d.glob("*.png"):
                maps.add(p.stem)
    return sorted(maps)


def _github_raw_to_api_url(url: str) -> Optional[str]:
    m = re.match(
        r"https?://raw\.githubusercontent\.com/([^/]+)/([^/]+)/(?:refs/heads/)?([^/]+)/(.+?)(?:\?.*)?$",
        url.strip(),
    )
    if not m:
        return None
    owner, repo, branch, path = m.groups()
    return f"https://api.github.com/repos/{owner}/{repo}/contents/{path}?ref={branch}"


def fetch_remote_bot_code(url: str) -> str:
    api_url = _github_raw_to_api_url(url)
    if api_url:
        try:
            req = urllib.request.Request(
                api_url,
                headers={
                    "User-Agent": "AetherTD-DiscordBot-Updater",
                    "Accept": "application/vnd.github.raw+json",
                    "Cache-Control": "no-cache",
                },
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                return resp.read().decode("utf-8-sig")
        except Exception:
            pass
    req = urllib.request.Request(
        url + ("&" if "?" in url else "?") + f"t={int(time.time())}",
        headers={
            "User-Agent": "AetherTD-DiscordBot-Updater",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        return resp.read().decode("utf-8-sig")


def restart_self_detached() -> None:
    release_single_instance_lock()
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    cmd = [sys.executable, str(BOT_FILE)]
    subprocess.Popen(cmd, cwd=str(BASE_DIR), creationflags=creationflags)
    os._exit(0)


CFG = load_config()
STATE = load_state()
IPC_DIR = Path(CFG["ipc_dir"])
MAIN_USER = CFG["main_user"]
ALLOWED_ID = CFG["allowed_user_id"]
UPDATE_URL = CFG["update_url"]

if STATE.get("notify_channel_id", 0) <= 0 and CFG["notify_channel_id"] > 0:
    STATE["notify_channel_id"] = CFG["notify_channel_id"]


def get_bg_user() -> str:
    ov = str(STATE.get("bg_user_override", "") or "").strip()
    return ov if ov else CFG["bg_user"]


def get_notify_channel_id() -> int:
    return int(STATE.get("notify_channel_id", 0) or CFG.get("notify_channel_id", 0) or 0)


def is_auto_update_enabled() -> bool:
    return bool(STATE.get("auto_update", CFG.get("auto_update", False)))


def get_auto_update_interval_min() -> int:
    val = int(STATE.get("auto_update_interval_min", CFG.get("auto_update_interval_min", 10)) or 10)
    return max(2, min(1440, val))


def is_alerts_enabled() -> bool:
    return bool(STATE.get("alerts_enabled", False))


def is_report_enabled() -> bool:
    return bool(STATE.get("report_enabled", False))


def get_report_interval_min() -> int:
    val = int(STATE.get("report_interval_min", 60) or 60)
    return max(5, min(1440, val))


async def apply_remote_update_if_available(
    reason: str = "수동 업데이트",
    channel_id: int = 0,
) -> tuple[str, str]:
    """원격 버전이 실행 중 버전과 디스크 파일 버전보다 엄격히 높을 때만 교체 (다운그레이드/동일 버전 거절)."""
    STATE["last_update_check"] = int(time.time())
    try:
        new_code = await asyncio.to_thread(fetch_remote_bot_code, UPDATE_URL)
    except Exception as e:
        msg = f"다운로드 실패: `{e}`"
        STATE["last_update_result"] = f"실패 ({e})"
        save_state(STATE)
        return "error", msg

    if not new_code.strip() or "discord" not in new_code or "AetherBot" not in new_code:
        msg = "받은 파일이 정상 `bot.py`가 아니라 업데이트를 취소했습니다."
        STATE["last_update_result"] = "취소 (비정상 파일)"
        save_state(STATE)
        return "error", msg

    try:
        compile(new_code, "bot.py", "exec")
    except SyntaxError as e:
        msg = f"문법 오류가 있어 업데이트를 취소했습니다: `{e}`"
        STATE["last_update_result"] = f"취소 (문법 오류: {e})"
        save_state(STATE)
        return "error", msg

    remote_ver = extract_version(new_code)
    if not remote_ver:
        msg = "원격 파일에서 `BOT_VERSION`을 찾지 못해 업데이트를 거절했습니다."
        STATE["last_update_result"] = "거절 (버전 정보 없음)"
        save_state(STATE)
        return "error", msg

    cur_code = read_text_shared(BOT_FILE)
    disk_ver = extract_version(cur_code) or BOT_VERSION

    remote_t = parse_version_tuple(remote_ver)
    running_t = parse_version_tuple(BOT_VERSION)
    disk_t = parse_version_tuple(disk_ver)

    # 동일 버전 또는 다운그레이드 원천 차단
    if remote_t <= running_t or remote_t <= disk_t:
        msg = (
            f"이미 최신 버전입니다. 파일 변경을 거절했습니다.\n"
            f"**실행 중:** `{BOT_VERSION}`  •  **디스크 파일:** `{disk_ver}`  •  **원격(GitHub):** `{remote_ver}`"
        )
        STATE["last_update_result"] = f"최신 유지 (원격 {remote_ver} ≤ 현재 {disk_ver})"
        save_state(STATE)
        return "latest", msg

    cur_hash = hashlib.sha256(cur_code.replace("\r\n", "\n").encode("utf-8")).hexdigest()
    new_hash = hashlib.sha256(new_code.replace("\r\n", "\n").encode("utf-8")).hexdigest()
    if cur_hash == new_hash:
        msg = f"이미 최신 버전입니다 (`{BOT_VERSION}`)."
        STATE["last_update_result"] = f"최신 버전 ({BOT_VERSION})"
        save_state(STATE)
        return "latest", msg

    new_notes = extract_changelog_for(new_code, remote_ver)
    try:
        bak = BOT_FILE.with_suffix(".py.bak")
        atomic_write_text(bak, cur_code)
        atomic_write_text(BOT_FILE, new_code)
    except Exception as e:
        msg = f"파일 교체 실패: `{e}`"
        STATE["last_update_result"] = f"교체 실패 ({e})"
        save_state(STATE)
        return "error", msg

    target_ch = channel_id or get_notify_channel_id()
    STATE["last_update_result"] = f"{BOT_VERSION} → {remote_ver} 교체 완료"
    STATE["pending_update"] = {
        "prev_version": BOT_VERSION,
        "new_version": remote_ver,
        "reason": reason,
        "channel_id": target_ch,
        "notes": new_notes,
        "timestamp": int(time.time()),
    }
    if target_ch > 0:
        STATE["notify_channel_id"] = target_ch
    save_state(STATE)
    return "updated", f"`{BOT_VERSION}` → `{remote_ver}` 교체 완료 (`config.json` 유지)."


class AetherBot(discord.Client):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self._bg_tasks_started = False

    async def setup_hook(self) -> None:
        gid = CFG["guild_id"]
        if gid > 0:
            guild = discord.Object(id=gid)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            self.tree.clear_commands(guild=None)
            await self.tree.sync()
            try:
                g_cmds = await self.tree.fetch_commands(guild=None)
                print(
                    f"[AetherTD Bot {BOT_VERSION}] 서버({gid}) 명령어 {len(synced)}개 동기화 완료 | "
                    f"남은 전역 명령어: {len(g_cmds)}개"
                )
            except Exception:
                print(f"[AetherTD Bot {BOT_VERSION}] 서버({gid}) 슬래시 명령어 {len(synced)}개 동기화 완료")
        else:
            synced = await self.tree.sync()
            print(
                f"[AetherTD Bot {BOT_VERSION}] 전역 슬래시 명령어 {len(synced)}개 동기화 완료 "
                "(config.json에 guild_id 설정 시 중복 방지 및 즉시 반영)"
            )


bot = AetherBot()


async def send_channel_embed(
    channel_id: int,
    title: str,
    body: str,
    color: int = ACCENT_COLOR,
    status_info: Optional[dict] = None,
    show_stats: bool = False,
    extra_file: Optional[discord.File] = None,
    image_filename: Optional[str] = None,
) -> bool:
    if channel_id <= 0:
        return False
    ch = bot.get_channel(channel_id)
    if ch is None:
        try:
            ch = await bot.fetch_channel(channel_id)
        except Exception:
            return False
    embed, icon_file = make_aether_embed(
        title=title,
        body=body,
        color=color,
        status_info=status_info,
        show_stats=show_stats,
    )
    if image_filename:
        embed.set_image(url=f"attachment://{image_filename}")
    files = []
    if icon_file is not None:
        files.append(icon_file)
    if extra_file is not None:
        files.append(extra_file)
    kwargs: dict = {"embed": embed}
    if files:
        kwargs["files"] = files
    try:
        await ch.send(**kwargs)
        return True
    except Exception:
        return False


async def post_pending_update_log() -> None:
    pending = STATE.get("pending_update")
    prev_ver = STATE.get("last_version", BOT_VERSION)
    if not pending and prev_ver == BOT_VERSION:
        return

    ch_id = 0
    if isinstance(pending, dict):
        ch_id = int(pending.get("channel_id", 0) or 0)
        prev_ver = str(pending.get("prev_version", prev_ver))
        reason = str(pending.get("reason", "업데이트"))
        notes = pending.get("notes") or CHANGELOG.get(BOT_VERSION, [])
    else:
        reason = "수동 교체"
        notes = CHANGELOG.get(BOT_VERSION, [])

    if ch_id <= 0:
        ch_id = get_notify_channel_id()

    if ch_id > 0:
        lines = [f"**버전:** `{prev_ver}` → **`{BOT_VERSION}`**  •  **방식:** {reason}"]
        if notes:
            lines.append("\n**변경 내역**")
            lines.extend(f"• {n}" for n in notes)
        sent = await send_channel_embed(
            ch_id,
            f"봇 업데이트 완료 ({BOT_VERSION})",
            "\n".join(lines),
            color=ACCENT_COLOR,
            show_stats=False,
        )
        if sent:
            print(f"[AetherTD Bot {BOT_VERSION}] 업데이트 로그 전송 완료 (채널 {ch_id})")

    STATE["pending_update"] = None
    STATE["last_version"] = BOT_VERSION
    save_state(STATE)


async def auto_update_loop() -> None:
    await bot.wait_until_ready()
    await asyncio.sleep(20)
    last_run = 0.0
    while not bot.is_closed():
        if is_auto_update_enabled():
            interval_sec = get_auto_update_interval_min() * 60
            now = time.monotonic()
            if now - last_run >= interval_sec:
                last_run = now
                status, msg = await apply_remote_update_if_available(
                    reason=f"자동 업데이트 ({get_auto_update_interval_min()}분 주기)",
                    channel_id=get_notify_channel_id(),
                )
                if status == "updated":
                    print(f"[AetherTD Bot {BOT_VERSION}] 자동 업데이트 감지 → 재시작 ({msg})")
                    await asyncio.sleep(1.0)
                    restart_self_detached()
                elif status == "error":
                    print(f"[AetherTD Bot {BOT_VERSION}] 자동 업데이트 확인 실패: {msg}")
        await asyncio.sleep(15)


async def monitor_alerts_loop() -> None:
    await bot.wait_until_ready()
    last_user = ""
    last_wins: Optional[int] = None
    last_losses: Optional[int] = None
    was_online: Optional[bool] = None
    offline_alerted = False
    mismatch_alerted = False

    while not bot.is_closed():
        await asyncio.sleep(5)
        if not is_alerts_enabled():
            continue
        ch_id = get_notify_channel_id()
        if ch_id <= 0:
            continue

        user = get_bg_user()
        if user != last_user:
            last_user = user
            last_wins = None
            last_losses = None
            was_online = None
            offline_alerted = False
            mismatch_alerted = False

        bg = parse_status(IPC_DIR, user)
        online = bool(bg.get("online"))

        if was_online is True and not online and not offline_alerted:
            offline_alerted = True
            await send_channel_embed(
                ch_id,
                f"오프라인 감지 ({user})",
                f"`{user}` 응답이 15초 이상 끊겼습니다. (`/가상세션확인`으로 상태를 확인하세요.)",
                color=ERROR_COLOR,
                status_info=bg,
                show_stats=False,
            )
        elif was_online is False and online:
            offline_alerted = False
            await send_channel_embed(
                ch_id,
                f"온라인 복구 ({user})",
                f"`{user}` 응답이 다시 연결되었습니다 (`{bg.get('version', '-')}`).",
                color=ACCENT_COLOR,
                status_info=bg,
                show_stats=False,
            )
        was_online = online

        if online and bg.get("exists"):
            w = int(bg["wins"]) if str(bg.get("wins", "")).isdigit() else 0
            l = int(bg["losses"]) if str(bg.get("losses", "")).isdigit() else 0
            if last_wins is not None and w > last_wins:
                await send_channel_embed(
                    ch_id,
                    f"승리 알림 ({user})",
                    f"**맵:** {bg.get('map', '-')}  •  **웨이브:** W{bg.get('wave', '0')}",
                    color=ACCENT_COLOR,
                    status_info=bg,
                    show_stats=True,
                )
            elif last_losses is not None and l > last_losses:
                await send_channel_embed(
                    ch_id,
                    f"패배 알림 ({user})",
                    f"**맵:** {bg.get('map', '-')}  •  **웨이브:** W{bg.get('wave', '0')}",
                    color=WARN_COLOR,
                    status_info=bg,
                    show_stats=True,
                )
            last_wins = w
            last_losses = l

            if MAIN_USER:
                mc = parse_status(IPC_DIR, MAIN_USER)
                mismatch = mc.get("exists") and (
                    bg.get("version") != mc.get("version")
                    or (bg.get("hash") and mc.get("hash") and bg["hash"] != mc["hash"])
                )
                if mismatch and not mismatch_alerted:
                    mismatch_alerted = True
                    reason = (
                        f"버전 불일치 (`{bg.get('version')}` ≠ `{mc.get('version')}`)"
                        if bg.get("version") != mc.get("version")
                        else "데이터 해시 불일치"
                    )
                    await send_channel_embed(
                        ch_id,
                        "메인/가상 동기화 경고",
                        f"`{user}`와 `{MAIN_USER}` 사이에 {reason}가 감지되었습니다.",
                        color=WARN_COLOR,
                        show_stats=False,
                    )
                elif not mismatch:
                    mismatch_alerted = False


async def periodic_report_loop() -> None:
    await bot.wait_until_ready()
    last_sent = time.monotonic()
    while not bot.is_closed():
        await asyncio.sleep(30)
        if not is_report_enabled():
            continue
        interval_sec = get_report_interval_min() * 60
        if time.monotonic() - last_sent < interval_sec:
            continue
        last_sent = time.monotonic()
        ch_id = get_notify_channel_id()
        if ch_id <= 0:
            continue
        user = get_bg_user()
        bg = parse_status(IPC_DIR, user)
        if not bg.get("exists"):
            continue
        state_txt = "일시정지" if bg["paused"] else ("실행 중" if bg["running"] else "대기 중")
        age_txt = "온라인" if bg["online"] else f"오프라인 ({int(bg['age'])}초 전)"
        body = (
            f"**계정:** `{user}`  •  **연결:** {age_txt}  •  **상태:** {state_txt}\n"
            f"**맵 / 웨이브:** {bg.get('map', '-')} / W{bg.get('wave', '0')}  •  **메모리:** {bg.get('ram_mb', '-')} MB"
        )
        thumb_file = IPC_DIR / f"thumb_{user}.jpg"
        extra = None
        img_name = None
        if thumb_file.exists():
            img_name = f"report_{user}_{int(time.time())}.jpg"
            extra = discord.File(str(thumb_file), filename=img_name)
        await send_channel_embed(
            ch_id,
            f"정기 리포트 ({get_report_interval_min()}분 주기)",
            body,
            color=ACCENT_COLOR if bg["online"] else ERROR_COLOR,
            status_info=bg,
            show_stats=True,
            extra_file=extra,
            image_filename=img_name,
        )


async def send_embed(
    interaction: discord.Interaction,
    title: str,
    body: str = "",
    color: int = ACCENT_COLOR,
    status_info: Optional[dict] = None,
    show_stats: bool = False,
    ephemeral: bool = False,
    followup: bool = False,
    extra_file: Optional[discord.File] = None,
    image_filename: Optional[str] = None,
    view: Optional[discord.ui.View] = None,
) -> None:
    if show_stats and status_info is None:
        status_info = parse_status(IPC_DIR, get_bg_user())
    embed, icon_file = make_aether_embed(
        title=title,
        body=body,
        color=color,
        status_info=status_info,
        show_stats=show_stats,
        use_icon=True,
    )
    if image_filename:
        embed.set_image(url=f"attachment://{image_filename}")
    files = []
    if icon_file is not None:
        files.append(icon_file)
    if extra_file is not None:
        files.append(extra_file)

    kwargs: dict = {"embed": embed}
    if files:
        kwargs["files"] = files
    if view is not None:
        kwargs["view"] = view
    if followup:
        await interaction.followup.send(**kwargs)
    else:
        kwargs["ephemeral"] = ephemeral
        await interaction.response.send_message(**kwargs)


async def check_owner(interaction: discord.Interaction) -> bool:
    if interaction.user.id != ALLOWED_ID:
        await send_embed(
            interaction,
            "접근 거부",
            "권한이 없습니다. 본인 계정에서만 사용할 수 있습니다.",
            color=ERROR_COLOR,
            ephemeral=True,
        )
        return False
    return True


async def capture_screenshot_embed(interaction: discord.Interaction) -> None:
    user = get_bg_user()
    bg = parse_status(IPC_DIR, user)
    want_file = IPC_DIR / "want_thumb.txt"
    thumb_file = IPC_DIR / f"thumb_{user}.jpg"
    before_mtime = thumb_file.stat().st_mtime if thumb_file.exists() else 0.0
    try:
        atomic_write_text(want_file, str(dotnet_utc_ticks()))
    except Exception as e:
        await send_embed(
            interaction, "캡처 요청 실패", f"`{e}`", color=ERROR_COLOR, status_info=bg, show_stats=False, followup=True
        )
        return

    updated = False
    for sec in range(1, 15):
        await asyncio.sleep(1.0)
        if sec % 4 == 0:
            try:
                atomic_write_text(want_file, str(dotnet_utc_ticks()))
            except OSError:
                pass
        if thumb_file.exists() and thumb_file.stat().st_mtime > before_mtime:
            updated = True
            break

    if thumb_file.exists():
        age_sec = int(max(0, time.time() - thumb_file.stat().st_mtime))
        note = "방금 캡처된 화면입니다." if updated else f"새 캡처 응답이 늦어 기존 화면({age_sec}초 전)을 보냅니다."
        fname = f"{user}_{int(time.time())}.jpg"
        await send_embed(
            interaction,
            f"가상 데스크톱 화면 ({user})",
            note,
            color=ACCENT_COLOR if updated else WARN_COLOR,
            status_info=bg,
            show_stats=True,
            followup=True,
            extra_file=discord.File(str(thumb_file), filename=fname),
            image_filename=fname,
        )
    else:
        await send_embed(
            interaction,
            "썸네일 없음",
            "가상 데스크톱 앱이 켜져 있고 제어 센터의 **'저부하 썸네일 저장'**이 켜져 있는지 확인하세요.",
            color=WARN_COLOR,
            status_info=bg,
            show_stats=False,
            followup=True,
        )


async def run_simple_remote_cmd(
    interaction: discord.Interaction,
    cmd: str,
    title: str,
    sent_desc: str,
    color: int = ACCENT_COLOR,
    arg: str = "",
    wait_ack: bool = True,
    show_stats: bool = False,
    already_deferred: bool = False,
) -> None:
    if not already_deferred:
        await interaction.response.defer(thinking=True)
    user = get_bg_user()
    bg = parse_status(IPC_DIR, user)
    _, ack = await send_cmd_and_wait_ack(
        IPC_DIR,
        user,
        cmd,
        arg=arg,
        wait_ack=wait_ack and bg.get("online", False),
    )
    ack_line = (
        format_ack_line(ack, offline=not bg.get("online", False))
        if wait_ack
        else "**응답:** 종료/재시작 명령이라 ACK를 대기하지 않습니다."
    )
    final_color = color
    if ack is not None and not ack["ok"]:
        final_color = ERROR_COLOR
    elif wait_ack and ack is None and bg.get("online", False):
        final_color = WARN_COLOR
    bg_after = parse_status(IPC_DIR, user) if show_stats else bg
    await send_embed(
        interaction,
        title,
        f"{sent_desc}\n{ack_line}",
        color=final_color,
        status_info=bg_after if bg_after.get("exists") else bg,
        show_stats=show_stats,
        followup=True,
    )


class ConfirmActionView(discord.ui.View):
    def __init__(self, cmd: str, title: str, sent_desc: str, color: int, wait_ack: bool) -> None:
        super().__init__(timeout=60)
        self.cmd = cmd
        self.title = title
        self.sent_desc = sent_desc
        self.color = color
        self.wait_ack = wait_ack

    @discord.ui.button(label="확인 실행", style=discord.ButtonStyle.danger, emoji="⚠️")
    async def btn_confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await check_owner(interaction):
            return
        await interaction.response.defer(thinking=True)
        try:
            await interaction.message.edit(view=None)
        except Exception:
            pass
        await run_simple_remote_cmd(
            interaction,
            self.cmd,
            self.title,
            self.sent_desc,
            color=self.color,
            wait_ack=self.wait_ack,
            show_stats=False,
            already_deferred=True,
        )

    @discord.ui.button(label="취소", style=discord.ButtonStyle.secondary)
    async def btn_cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await check_owner(interaction):
            return
        embed, icon_file = make_aether_embed(
            "명령 취소됨", f"`{self.cmd}` 실행이 취소되었습니다.", color=WARN_COLOR, show_stats=False
        )
        await interaction.response.edit_message(
            embed=embed, view=None, attachments=[icon_file] if icon_file else []
        )


class StatusControlView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=300)

    @discord.ui.button(label="스샷", style=discord.ButtonStyle.secondary, emoji="📷")
    async def btn_shot(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await check_owner(interaction):
            return
        await interaction.response.defer(thinking=True)
        await capture_screenshot_embed(interaction)

    @discord.ui.button(label="도크", style=discord.ButtonStyle.secondary, emoji="🧲")
    async def btn_dock(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await check_owner(interaction):
            return
        user = get_bg_user()
        await run_simple_remote_cmd(
            interaction, "AUTO_DOCK", "Roblox 자동 도크", f"`{user}`에 자동 도킹 명령(`AUTO_DOCK`)을 보냈습니다."
        )

    @discord.ui.button(label="일시정지", style=discord.ButtonStyle.primary, emoji="⏯️")
    async def btn_pause(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await check_owner(interaction):
            return
        user = get_bg_user()
        await run_simple_remote_cmd(
            interaction,
            "PAUSE",
            "AetherTD 일시정지/재개",
            f"`{user}`에 일시정지/재개 명령(`PAUSE`)을 보냈습니다.",
            show_stats=True,
        )

    @discord.ui.button(label="중지", style=discord.ButtonStyle.secondary, emoji="⏹️")
    async def btn_stop(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await check_owner(interaction):
            return
        user = get_bg_user()
        await run_simple_remote_cmd(
            interaction,
            "STOP",
            "AetherTD 매크로 중지",
            f"`{user}`에 중지 명령(`STOP`)을 보냈습니다.",
            show_stats=True,
        )

    @discord.ui.button(label="긴급정지", style=discord.ButtonStyle.danger, emoji="🚨")
    async def btn_panic(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await check_owner(interaction):
            return
        user = get_bg_user()
        await run_simple_remote_cmd(
            interaction,
            "PANIC",
            "AetherTD 긴급 정지 (F9)",
            f"`{user}`에 비상 정지 명령(`PANIC`)을 보냈습니다.",
            color=ERROR_COLOR,
            show_stats=True,
        )


async def auto_name_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    autos_dir = get_autos_dir()
    if not autos_dir.exists():
        return []
    cur = current.lower()
    names = sorted(p.stem for p in autos_dir.glob("*.atd") if cur in p.stem.lower())
    return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names[:25]]


async def map_name_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bg = parse_status(IPC_DIR, get_bg_user())
    cur = current.lower()
    names = [m for m in get_available_maps(bg) if cur in m.lower()]
    return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names[:25]]


async def account_name_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    if not IPC_DIR.exists():
        return []
    cur = current.lower()
    names = sorted(
        p.stem.replace("status_", "", 1)
        for p in IPC_DIR.glob("status_*.txt")
        if cur in p.stem.lower()
    )
    return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names[:25]]


async def version_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    cur = current.lower()
    vers = [v for v in CHANGELOG.keys() if cur in v.lower()]
    return [app_commands.Choice(name=v, value=v) for v in vers[:25]]


@bot.event
async def on_ready() -> None:
    print(f"[AetherTD Bot {BOT_VERSION}] 로그인 완료: {bot.user} | 대상 계정: {get_bg_user()}")
    if not bot._bg_tasks_started:
        bot._bg_tasks_started = True
        asyncio.create_task(post_pending_update_log())
        asyncio.create_task(auto_update_loop())
        asyncio.create_task(monitor_alerts_loop())
        asyncio.create_task(periodic_report_loop())


@bot.tree.command(name="도움말", description="사용 가능한 모든 슬래시 명령어를 기능별로 안내합니다.")
async def cmd_help(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    body = "\n\n".join(
        [
            "**상태 · 모니터**\n"
            "`/상태` 실시간 상태 + 버튼  •  `/스샷` 화면 캡처  •  `/전적` 승률·전적\n"
            "`/계정목록` 전체 계정 상태  •  `/계정전환 [계정명]` 제어 대상 변경\n"
            "`/시스템상태` 프로세스 RAM·디스크  •  `/로그 [줄수]` · `/로그검색 [키워드]`",
            "**가상 데스크톱 · 앱**\n"
            "`/가상데스크톱켜기` RDP 접속  •  `/가상데스크톱닫기` RDP 창 닫기\n"
            "`/가상세션확인` 세션·앱·Roblox 상태\n"
            "`/가상앱켜기` · `/앱재실행` · `/앱종료`(확인)  •  `/로블록스재실행` · `/로블록스종료`(확인)",
            "**매크로 제어 · 오토**\n"
            "`/시작 [오토명]` · `/중지` · `/일시정지` · `/긴급정지` · `/도크`\n"
            "`/오토목록` · `/오토전송 [오토명]` · `/맵변경 [맵]`",
            "**알림 · 봇 관리**\n"
            "`/알림채널지정` 로그/알림 채널 지정  •  `/알림설정 [켜기]` 승패·오프라인 자동 알림\n"
            "`/정기보고 [켜기] [분]` 정기 상태+스샷 보고\n"
            "`/버전` · `/업데이트로그 [버전]` · `/설정확인`\n"
            "`/업데이트` · `/자동업데이트` · `/롤백` · `/봇재시작`",
        ]
    )
    await send_embed(interaction, f"AetherTD 봇 도움말 ({BOT_VERSION})", body, show_stats=False, ephemeral=True)


@bot.tree.command(name="업데이트로그", description="현재 버전 또는 지정한 버전의 변경 내역을 확인합니다.")
@app_commands.describe(버전="조회할 버전 (비우면 현재 버전)")
@app_commands.autocomplete(버전=version_autocomplete)
async def cmd_changelog(interaction: discord.Interaction, 버전: Optional[str] = None) -> None:
    if not await check_owner(interaction):
        return
    ver = (버전 or BOT_VERSION).strip()
    notes = CHANGELOG.get(ver)
    if not notes:
        avail = ", ".join(f"`{v}`" for v in CHANGELOG.keys())
        await send_embed(
            interaction,
            "업데이트 로그 없음",
            f"`{ver}` 기록이 없습니다.\n조회 가능한 버전: {avail}",
            color=WARN_COLOR,
            show_stats=False,
            ephemeral=True,
        )
        return
    body = "\n".join(f"• {n}" for n in notes)
    await send_embed(interaction, f"업데이트 로그 ({ver})", body, show_stats=False)


@bot.tree.command(name="버전", description="현재 봇 버전과 연동된 ATDS 버전, 마지막 업데이트 확인 결과를 봅니다.")
async def cmd_version(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    bg = parse_status(IPC_DIR, get_bg_user())
    app_ver = bg.get("version", "오프라인") if bg.get("exists") else "미감지"
    auto_txt = f"켜짐 ({get_auto_update_interval_min()}분 주기)" if is_auto_update_enabled() else "꺼짐"
    last_chk = int(STATE.get("last_update_check", 0) or 0)
    last_chk_txt = f"<t:{last_chk}:R>" if last_chk > 0 else "없음"
    last_res = STATE.get("last_update_result", "아직 확인 안 함")
    await send_embed(
        interaction,
        "AetherTD 봇 버전 정보",
        f"**봇 버전:** `{BOT_VERSION}`\n"
        f"**대상 ATDS 버전:** `{app_ver}`\n"
        f"**자동 업데이트:** {auto_txt}\n"
        f"**마지막 확인:** {last_chk_txt} — {last_res}\n"
        f"**업데이트 주소:** {UPDATE_URL}",
        show_stats=False,
        ephemeral=True,
    )


@bot.tree.command(name="설정확인", description="토큰을 제외한 현재 봇 설정과 알림 채널을 점검합니다.")
async def cmd_check_config(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    gid = CFG["guild_id"]
    ch_id = get_notify_channel_id()
    auto_txt = f"켜짐 ({get_auto_update_interval_min()}분 주기)" if is_auto_update_enabled() else "꺼짐"
    bak_exists = "있음" if BOT_FILE.with_suffix(".py.bak").exists() else "없음"
    icon_p = find_icon_path()
    body = (
        f"**대상 계정 (`bg_user`):** `{get_bg_user()}`\n"
        f"**메인 계정 (`main_user`):** `{MAIN_USER or '-'}`\n"
        f"**IPC 경로:** `{IPC_DIR}`\n"
        f"**서버 ID (`guild_id`):** `{gid}` {'(즉시 동기화 · 중복 정리 활성)' if gid > 0 else '(⚠️ 0이면 중복·지연 발생)'}\n"
        f"**알림 채널 ID:** `{ch_id if ch_id > 0 else '미지정 (/알림채널지정 사용)'}`\n"
        f"**자동 업데이트:** {auto_txt}\n"
        f"**롤백 백업 (`bot.py.bak`):** {bak_exists}\n"
        f"**썸네일 파일:** `{icon_p if icon_p else '없음'}`"
    )
    await send_embed(interaction, "봇 설정 점검", body, show_stats=False, ephemeral=True)


@bot.tree.command(name="알림채널지정", description="현재 채널을 업데이트 로그·자동 알림·정기 보고 채널로 지정합니다.")
async def cmd_set_notify_channel(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    ch_id = interaction.channel_id or 0
    STATE["notify_channel_id"] = ch_id
    save_state(STATE)
    await send_embed(
        interaction,
        "알림 채널 지정 완료",
        f"앞으로 업데이트 로그, 자동 알림, 정기 리포트를 <#{ch_id}> 채널로 전송합니다.",
        show_stats=False,
    )


@bot.tree.command(name="알림설정", description="승리/패배·오프라인 전환(최초 1회)·버전 불일치 자동 알림을 켜거나 끕니다.")
@app_commands.describe(켜기="자동 알림 활성화 여부")
async def cmd_alerts(interaction: discord.Interaction, 켜기: bool) -> None:
    if not await check_owner(interaction):
        return
    STATE["alerts_enabled"] = 켜기
    if get_notify_channel_id() <= 0 and interaction.channel_id:
        STATE["notify_channel_id"] = interaction.channel_id
    save_state(STATE)
    ch_id = get_notify_channel_id()
    await send_embed(
        interaction,
        "자동 알림 설정 변경",
        f"**상태:** {'**켜짐**' if 켜기 else '**꺼짐**'}\n"
        f"**알림 채널:** {f'<#{ch_id}>' if ch_id > 0 else '미지정'}\n"
        "감시 항목: 승리/패배, 오프라인 전환(최초 1회), 온라인 복구, 버전/데이터 불일치",
        show_stats=False,
    )


@bot.tree.command(name="정기보고", description="지정 분마다 상태와 스샷을 자동으로 전송합니다.")
@app_commands.describe(
    켜기="정기 리포트 활성화 여부",
    분="전송 주기 (5~1440분, 기본 현재 값)",
)
async def cmd_report(interaction: discord.Interaction, 켜기: bool, 분: Optional[int] = None) -> None:
    if not await check_owner(interaction):
        return
    STATE["report_enabled"] = 켜기
    if 분 is not None:
        STATE["report_interval_min"] = max(5, min(1440, 분))
    if get_notify_channel_id() <= 0 and interaction.channel_id:
        STATE["notify_channel_id"] = interaction.channel_id
    save_state(STATE)
    ch_id = get_notify_channel_id()
    await send_embed(
        interaction,
        "정기 리포트 설정 변경",
        f"**상태:** {'**켜짐**' if 켜기 else '**꺼짐**'} ({get_report_interval_min()}분 주기)\n"
        f"**전송 채널:** {f'<#{ch_id}>' if ch_id > 0 else '미지정'}",
        show_stats=False,
    )


@bot.tree.command(name="자동업데이트", description="일정 분마다 GitHub 업데이트를 자동 확인/적용합니다.")
@app_commands.describe(
    켜기="자동 업데이트 활성화 여부",
    분="확인 주기 (분 단위, 최소 2 ~ 최대 1440, 기본 현재 값)",
)
async def cmd_auto_update(
    interaction: discord.Interaction,
    켜기: bool,
    분: Optional[int] = None,
) -> None:
    if not await check_owner(interaction):
        return
    STATE["auto_update"] = 켜기
    if 분 is not None:
        STATE["auto_update_interval_min"] = max(2, min(1440, 분))
    if get_notify_channel_id() <= 0 and interaction.channel_id:
        STATE["notify_channel_id"] = interaction.channel_id
    save_state(STATE)
    interval = get_auto_update_interval_min()
    ch_id = get_notify_channel_id()
    status_txt = f"**켜짐** ({interval}분마다 확인)" if 켜기 else "**꺼짐**"
    ch_txt = f"<#{ch_id}>" if ch_id > 0 else "미지정"
    await send_embed(
        interaction,
        "자동 업데이트 설정 변경",
        f"**상태:** {status_txt}\n**업데이트 로그 채널:** {ch_txt}",
        show_stats=False,
    )


@bot.tree.command(name="업데이트", description="GitHub에서 최신 bot.py를 받아와 설정(config.json) 유지 후 재시작합니다.")
async def cmd_update(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await interaction.response.defer(thinking=True)
    status, msg = await apply_remote_update_if_available(
        reason="수동 `/업데이트`",
        channel_id=interaction.channel_id or 0,
    )
    if status == "error":
        await send_embed(interaction, "업데이트 실패", msg, color=ERROR_COLOR, show_stats=False, followup=True)
        return
    if status == "latest":
        await send_embed(interaction, "최신 버전 확인", msg, show_stats=False, followup=True)
        return
    await send_embed(
        interaction,
        "AetherTD 봇 업데이트 완료",
        f"{msg}\n잠시 후 자동으로 재시작하며, 완료되면 이 채널에 변경 내역을 보냅니다.",
        show_stats=False,
        followup=True,
    )
    await asyncio.sleep(1.5)
    restart_self_detached()


@bot.tree.command(name="롤백", description="백업된 이전 버전(bot.py.bak)으로 되돌리고 재시작합니다.")
async def cmd_rollback(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    bak = BOT_FILE.with_suffix(".py.bak")
    if not bak.exists():
        await send_embed(
            interaction, "롤백 실패", "백업 파일(`bot.py.bak`)이 없습니다.", color=WARN_COLOR, show_stats=False, ephemeral=True
        )
        return
    bak_code = read_text_shared(bak)
    if not bak_code.strip():
        await send_embed(
            interaction, "롤백 실패", "백업 파일이 비어 있습니다.", color=ERROR_COLOR, show_stats=False, ephemeral=True
        )
        return
    try:
        compile(bak_code, "bot.py.bak", "exec")
    except SyntaxError as e:
        await send_embed(
            interaction, "롤백 취소", f"백업 파일에 문법 오류가 있습니다: `{e}`", color=ERROR_COLOR, show_stats=False, ephemeral=True
        )
        return
    prev_ver = extract_version(bak_code) or "알 수 없음"
    atomic_write_text(BOT_FILE, bak_code)
    STATE["pending_update"] = {
        "prev_version": BOT_VERSION,
        "new_version": prev_ver,
        "reason": "수동 `/롤백`",
        "channel_id": interaction.channel_id or get_notify_channel_id(),
        "notes": [f"`bot.py.bak` (`{prev_ver}`) 버전으로 복구됨"],
        "timestamp": int(time.time()),
    }
    save_state(STATE)
    await send_embed(
        interaction,
        "이전 버전 롤백",
        f"`{BOT_VERSION}` → `{prev_ver}` 복구를 완료했습니다. 잠시 후 재시작합니다.",
        color=WARN_COLOR,
        show_stats=False,
    )
    await asyncio.sleep(1.5)
    restart_self_detached()


@bot.tree.command(name="봇재시작", description="현재 디스코드 봇 프로세스를 재시작합니다.")
async def cmd_restart_bot(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await send_embed(interaction, "AetherTD 봇 재시작", "봇 프로세스를 다시 시작합니다...", show_stats=False)
    await asyncio.sleep(1.5)
    restart_self_detached()


@bot.tree.command(name="가상데스크톱켜기", description="저장된 .rdp 파일로 가상 데스크톱(RDP) 접속 창을 엽니다.")
async def cmd_open_rdp(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    rdp_path = find_rdp_path()
    if rdp_path is None:
        await send_embed(
            interaction,
            "RDP 파일 없음",
            "`AetherTD_Background.rdp` 파일을 찾을 수 없습니다.\n먼저 `AetherTD Studio`에서 **'.rdp 저장'**을 한 번 실행해 주세요.",
            color=WARN_COLOR,
            show_stats=False,
        )
        return
    try:
        subprocess.Popen(["mstsc.exe", str(rdp_path)])
        await send_embed(
            interaction,
            "가상 데스크톱 실행",
            f"`{rdp_path.name}` 파일로 RDP 접속 창(`mstsc.exe`)을 열었습니다.\n자격 증명이 저장되어 있으면 자동으로 로그인됩니다.",
            show_stats=False,
        )
    except Exception as e:
        await send_embed(interaction, "가상 데스크톱 실행 실패", f"`{e}`", color=ERROR_COLOR, show_stats=False)


@bot.tree.command(name="가상데스크톱닫기", description="메인 PC의 RDP 창(mstsc.exe)만 닫습니다. (세션은 Disc로 유지)")
async def cmd_close_rdp(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = await asyncio.to_thread(
            subprocess.run,
            ["taskkill", "/IM", "mstsc.exe", "/F"],
            capture_output=True,
            text=True,
            timeout=5,
            errors="replace",
            creationflags=creationflags,
        )
        if res.returncode == 0:
            await send_embed(
                interaction,
                "가상 데스크톱 창 닫음",
                "`mstsc.exe` 창을 종료했습니다. 가상 세션은 `Disc` 상태로 유지됩니다.",
                show_stats=False,
            )
        else:
            await send_embed(
                interaction,
                "열린 RDP 창 없음",
                "현재 실행 중인 `mstsc.exe` 프로세스가 없습니다.",
                color=WARN_COLOR,
                show_stats=False,
            )
    except Exception as e:
        await send_embed(interaction, "RDP 닫기 실패", f"`{e}`", color=ERROR_COLOR, show_stats=False)


@bot.tree.command(name="가상세션확인", description="가상 계정의 Windows 세션(Active/Disc/로그오프) 및 앱·Roblox 실행 여부를 확인합니다.")
async def cmd_check_session(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await interaction.response.defer(thinking=True)
    user = get_bg_user()
    bg = parse_status(IPC_DIR, user)
    sess, app_on, rbx_on = await asyncio.to_thread(probe_three_state, user)
    if bg.get("online"):
        app_on = "실행 중"
    body = (
        f"**대상 계정:** `{user}`\n"
        f"**세션:** **{sess}**\n"
        f"**앱 (`AetherTD_Studio`):** **{app_on}**\n"
        f"**Roblox:** **{rbx_on}**"
    )
    await send_embed(
        interaction,
        "가상 세션 상태 확인",
        body,
        color=ACCENT_COLOR if "Active" in sess or "Disc" in sess else WARN_COLOR,
        show_stats=False,
        followup=True,
    )


@bot.tree.command(name="시스템상태", description="AetherTD/Roblox 프로세스 메모리와 PC 디스크 여유 공간을 확인합니다.")
async def cmd_sys_status(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await interaction.response.defer(thinking=True)
    procs = await asyncio.to_thread(collect_system_processes)
    disk_path = "C:\\" if os.name == "nt" else "/"
    try:
        du = shutil.disk_usage(disk_path)
        free_gb = du.free / (1024 ** 3)
        total_gb = du.total / (1024 ** 3)
        disk_txt = f"{free_gb:.1f} GB 남음 / {total_gb:.1f} GB"
    except Exception:
        disk_txt = "확인 불가"

    lines = [f"**디스크 (`{disk_path}`):** {disk_txt}"]
    if procs:
        lines.append("\n**실행 중인 관련 프로세스**")
        for img, pid, mem, user in procs[:15]:
            lines.append(f"• `{img}` (PID `{pid}`) — {mem} / `{user}`")
    else:
        lines.append("\n실행 중인 `AetherTD_Studio` / `Roblox` / `mstsc` 프로세스가 없습니다.")
    await send_embed(interaction, "시스템 상태", "\n".join(lines), show_stats=False, followup=True)


@bot.tree.command(name="상태", description="가상 데스크톱 및 메인 컴퓨터 상태를 확인하고 빠른 제어 버튼을 표시합니다.")
async def cmd_status(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await interaction.response.defer(thinking=True)
    user = get_bg_user()
    bg = parse_status(IPC_DIR, user)
    mc = parse_status(IPC_DIR, MAIN_USER) if MAIN_USER else {"exists": False}
    sess, app_on, rbx_on = await asyncio.to_thread(probe_three_state, user)
    if bg.get("online"):
        app_on = "실행 중"

    parts = [
        f"**대상 계정:** `{user}`  •  세션: **{sess}** / 앱: **{app_on}** / Roblox: **{rbx_on}**"
    ]
    if bg.get("exists"):
        state_txt = "일시정지" if bg["paused"] else ("실행 중" if bg["running"] else "대기 중")
        age_txt = "온라인" if bg["online"] else f"오프라인 ({int(bg['age'])}초 전)"
        parts.append(
            f"**연결 상태:** {age_txt}  •  **매크로:** {state_txt} (`{bg['version']}`)\n"
            f"**맵 / 웨이브:** {bg['map']} / W{bg['wave']}  •  **배치:** {bg['placements']}\n"
            f"**메모리:** {bg['ram_mb']} MB  •  **해상도:** {bg['res']} ({bg['dpi']}%)"
        )
        if bg.get("last_log"):
            parts.append(f"**최근 로그:** `{bg['last_log'][:180]}`")
    else:
        parts.append("아직 상태 파일이 없습니다. 가상 데스크톱 앱을 한 번 실행해 주세요.")

    if mc.get("exists"):
        mc_state = "온라인" if mc["online"] else f"{int(mc['age'])}초 전"
        ver_warn = ""
        if bg.get("online") and bg.get("version") != mc.get("version"):
            ver_warn = f" ⚠️ 버전 불일치 ({bg['version']} ≠ {mc['version']})"
        elif bg.get("online") and bg.get("hash") and mc.get("hash") and bg["hash"] != mc["hash"]:
            ver_warn = " ⚠️ 데이터 불일치"
        parts.append(
            f"**메인 컴퓨터 ({MAIN_USER}):** {mc_state} (`{mc['version']}`){ver_warn}"
        )

    await send_embed(
        interaction,
        "AetherTD 상태 모니터",
        "\n\n".join(parts),
        color=ACCENT_COLOR if bg.get("online") else ERROR_COLOR,
        status_info=bg,
        show_stats=True,
        followup=True,
        view=StatusControlView(),
    )


@bot.tree.command(name="전적", description="현재 계정의 승률·전적·실행 시간을 요약합니다.")
async def cmd_stats(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    bg = parse_status(IPC_DIR, user)
    if not bg.get("exists"):
        await send_embed(
            interaction, "전적 없음", "아직 상태 파일이 없습니다.", color=WARN_COLOR, show_stats=False, ephemeral=True
        )
        return
    w = int(bg["wins"]) if str(bg.get("wins", "")).isdigit() else 0
    l = int(bg["losses"]) if str(bg.get("losses", "")).isdigit() else 0
    total = w + l
    wr = (w / total * 100.0) if total > 0 else 0.0
    body = (
        f"**계정:** `{user}`  •  **맵:** {bg.get('map', '-')}\n"
        f"**현재 웨이브:** W{bg.get('wave', '0')}  •  **배치:** {bg.get('placements', '0')}\n"
        f"**승률:** `{wr:.1f}%`"
    )
    await send_embed(interaction, "전적 요약", body, status_info=bg, show_stats=True)


@bot.tree.command(name="계정목록", description="공용 IPC 폴더에 감지된 모든 계정의 온라인 상태를 확인합니다.")
async def cmd_accounts(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    if not IPC_DIR.exists():
        await send_embed(interaction, "계정 목록", "IPC 폴더가 없습니다.", color=WARN_COLOR, show_stats=False, ephemeral=True)
        return
    files = sorted(IPC_DIR.glob("status_*.txt"))
    if not files:
        await send_embed(interaction, "계정 목록", "감지된 계정 상태 파일이 없습니다.", color=WARN_COLOR, show_stats=False, ephemeral=True)
        return
    cur_target = get_bg_user()
    rows = []
    for f in files:
        u = f.stem.replace("status_", "", 1)
        st = parse_status(IPC_DIR, u)
        if not st.get("exists"):
            continue
        mark = "🟢" if st["online"] else "⚫"
        sel = " *(현재 제어 중)*" if u.lower() == cur_target.lower() else ""
        run_txt = "일시정지" if st["paused"] else ("실행 중" if st["running"] else "대기 중")
        rows.append(
            f"{mark} **`{u}`**{sel} — {run_txt} · W{st['wave']} · 승 {st['wins']} / 패 {st['losses']} (`{st['version']}`)"
        )
    await send_embed(interaction, f"감지된 계정 ({len(rows)}개)", "\n".join(rows), show_stats=False)


@bot.tree.command(name="계정전환", description="재시작 없이 봇이 제어할 대상 계정을 즉시 전환합니다.")
@app_commands.describe(계정명="전환할 Windows 계정 이름 (예: AetherBG)")
@app_commands.autocomplete(계정명=account_name_autocomplete)
async def cmd_switch_account(interaction: discord.Interaction, 계정명: str) -> None:
    if not await check_owner(interaction):
        return
    target = 계정명.strip()
    if not target:
        await send_embed(interaction, "계정 전환 실패", "계정 이름을 입력해 주세요.", color=WARN_COLOR, show_stats=False, ephemeral=True)
        return
    prev = get_bg_user()
    STATE["bg_user_override"] = target
    save_state(STATE)
    st = parse_status(IPC_DIR, target)
    st_txt = "온라인" if st.get("online") else ("오프라인" if st.get("exists") else "상태 파일 없음")
    await send_embed(
        interaction,
        "제어 대상 계정 전환",
        f"`{prev}` → **`{target}`** (상태: {st_txt})",
        show_stats=False,
    )


@bot.tree.command(name="스샷", description="가상 데스크톱 화면을 캡처해 전송합니다.")
async def cmd_screenshot(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await interaction.response.defer(thinking=True)
    await capture_screenshot_embed(interaction)


@bot.tree.command(name="오토목록", description="메인 컴퓨터에 저장된 오토 파일(.atd) 목록을 봅니다.")
async def cmd_auto_list(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    autos_dir = get_autos_dir()
    if not autos_dir.exists():
        await send_embed(interaction, "오토 목록", "오토 폴더가 아직 없습니다.", color=WARN_COLOR, show_stats=False, ephemeral=True)
        return
    files = sorted(p.stem for p in autos_dir.glob("*.atd"))
    if not files:
        await send_embed(interaction, "오토 목록", "저장된 오토 파일(`.atd`)이 없습니다.", color=WARN_COLOR, show_stats=False, ephemeral=True)
        return
    text = "\n".join(f"• `{name}`" for name in files[:30])
    if len(files) > 30:
        text += f"\n… 외 {len(files) - 30}개"
    await send_embed(interaction, f"저장된 오토 목록 ({len(files)}개)", text, show_stats=False)


@bot.tree.command(name="시작", description="가상 데스크톱에서 매크로를 시작합니다. (오토명 입력 시 전송 후 실행)")
@app_commands.describe(오토명="메인 컴퓨터 autos 폴더에 있는 .atd 파일 이름(확장자 제외, 선택)")
@app_commands.autocomplete(오토명=auto_name_autocomplete)
async def cmd_start(interaction: discord.Interaction, 오토명: Optional[str] = None) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    if 오토명:
        name = 오토명.strip()
        src = get_autos_dir() / f"{name}.atd"
        if not src.exists():
            await send_embed(
                interaction,
                "오토 파일 없음",
                f"`{name}.atd` 파일을 찾을 수 없습니다. `/오토목록`으로 이름을 확인하세요.",
                color=WARN_COLOR,
                show_stats=False,
                ephemeral=True,
            )
            return
        content = read_text_shared(src)
        atomic_write_text(IPC_DIR / f"auto_push_{user}.atd", content)
        await run_simple_remote_cmd(
            interaction,
            "START_AUTO",
            "AetherTD 매크로 원격 시작",
            f"오토 **`{name}`** 전송 후 `{user}`에서 실행 명령(`START_AUTO`)을 보냈습니다.",
            arg=name,
            show_stats=True,
        )
    else:
        await run_simple_remote_cmd(
            interaction,
            "START",
            "AetherTD 매크로 원격 시작",
            f"`{user}`에 시작 명령(`START`)을 보냈습니다.",
            show_stats=True,
        )


@bot.tree.command(name="오토전송", description="매크로를 시작하지 않고 오토 파일(.atd)만 가상 데스크톱에 적용합니다.")
@app_commands.describe(오토명="메인 컴퓨터 autos 폴더에 있는 .atd 파일 이름(확장자 제외)")
@app_commands.autocomplete(오토명=auto_name_autocomplete)
async def cmd_push_auto(interaction: discord.Interaction, 오토명: str) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    name = 오토명.strip()
    src = get_autos_dir() / f"{name}.atd"
    if not src.exists():
        await send_embed(
            interaction,
            "오토 파일 없음",
            f"`{name}.atd` 파일을 찾을 수 없습니다. `/오토목록`으로 이름을 확인하세요.",
            color=WARN_COLOR,
            show_stats=False,
            ephemeral=True,
        )
        return
    content = read_text_shared(src)
    atomic_write_text(IPC_DIR / f"auto_push_{user}.atd", content)
    await run_simple_remote_cmd(
        interaction,
        "PUSH_AUTO",
        "오토 파일 원격 전송",
        f"오토 **`{name}`**을 `{user}`에 적용합니다 (`PUSH_AUTO`).",
        arg=name,
        show_stats=False,
    )


@bot.tree.command(name="맵변경", description="가상 데스크톱의 선택 맵을 변경합니다.")
@app_commands.describe(맵="변경할 맵 이름")
@app_commands.autocomplete(맵=map_name_autocomplete)
async def cmd_set_map(interaction: discord.Interaction, 맵: str) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    await run_simple_remote_cmd(
        interaction,
        "SET_MAP",
        "맵 원격 변경",
        f"`{user}`의 맵을 **`{맵.strip()}`**(으)로 변경합니다 (`SET_MAP`).",
        arg=맵.strip(),
        show_stats=False,
    )


@bot.tree.command(name="중지", description="가상 데스크톱 매크로를 중지합니다.")
async def cmd_stop(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    await run_simple_remote_cmd(
        interaction,
        "STOP",
        "AetherTD 매크로 중지",
        f"`{user}`에 중지 명령(`STOP`)을 보냈습니다.",
        show_stats=True,
    )


@bot.tree.command(name="일시정지", description="가상 데스크톱 매크로를 일시정지/재개합니다.")
async def cmd_pause(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    await run_simple_remote_cmd(
        interaction,
        "PAUSE",
        "AetherTD 일시정지/재개",
        f"`{user}`에 일시정지/재개 명령(`PAUSE`)을 보냈습니다.",
        show_stats=True,
    )


@bot.tree.command(name="긴급정지", description="가상 데스크톱 매크로를 즉시 비상 정지(F9)합니다.")
async def cmd_panic(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    await run_simple_remote_cmd(
        interaction,
        "PANIC",
        "AetherTD 긴급 정지 (F9)",
        f"`{user}`에 비상 정지 명령(`PANIC`)을 보냈습니다.",
        color=ERROR_COLOR,
        show_stats=True,
    )


@bot.tree.command(name="도크", description="가상 데스크톱에서 Roblox 자동 도킹을 실행합니다.")
async def cmd_dock(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    await run_simple_remote_cmd(
        interaction,
        "AUTO_DOCK",
        "Roblox 자동 도크",
        f"`{user}`에 자동 도킹 명령(`AUTO_DOCK`)을 보냈습니다.",
        show_stats=False,
    )


@bot.tree.command(name="로블록스재실행", description="가상 데스크톱의 Roblox를 재실행합니다.")
async def cmd_restart_rbx(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    await run_simple_remote_cmd(
        interaction,
        "RESTART_ROBLOX",
        "Roblox 재실행",
        f"`{user}`에 Roblox 재실행 명령(`RESTART_ROBLOX`)을 보냈습니다.",
        color=WARN_COLOR,
        show_stats=False,
    )


@bot.tree.command(name="로블록스종료", description="가상 데스크톱의 Roblox 프로세스를 종료합니다. (확인 버튼)")
async def cmd_close_rbx(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    view = ConfirmActionView(
        cmd="CLOSE_ROBLOX",
        title="Roblox 종료",
        sent_desc=f"`{user}`에 Roblox 종료 명령(`CLOSE_ROBLOX`)을 보냈습니다.",
        color=WARN_COLOR,
        wait_ack=True,
    )
    await send_embed(
        interaction,
        "Roblox 종료 확인",
        f"정말 `{user}`의 Roblox를 종료할까요?",
        color=WARN_COLOR,
        show_stats=False,
        view=view,
    )


@bot.tree.command(name="앱재실행", description="가상 데스크톱의 AetherTD_Studio.exe를 재실행합니다.")
async def cmd_restart_app(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    await run_simple_remote_cmd(
        interaction,
        "RESTART_APP",
        "가상 데스크톱 앱 재실행",
        f"`{user}`의 `AetherTD_Studio.exe` 재실행 명령(`RESTART_APP`)을 보냈습니다.",
        color=WARN_COLOR,
        wait_ack=False,
        show_stats=False,
    )


@bot.tree.command(name="앱종료", description="가상 데스크톱의 AetherTD_Studio.exe를 종료합니다. (확인 버튼)")
async def cmd_exit_app(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    view = ConfirmActionView(
        cmd="EXIT_APP",
        title="가상 데스크톱 앱 종료",
        sent_desc=f"`{user}`의 `AetherTD_Studio.exe` 종료 명령(`EXIT_APP`)을 보냈습니다.",
        color=ERROR_COLOR,
        wait_ack=False,
    )
    await send_embed(
        interaction,
        "앱 종료 확인",
        f"정말 `{user}`의 `AetherTD_Studio.exe`를 종료할까요?",
        color=ERROR_COLOR,
        show_stats=False,
        view=view,
    )


@bot.tree.command(name="가상앱켜기", description="가상 데스크톱의 AetherTD_Studio.exe 실행 작업을 호출합니다.")
async def cmd_launch_bg(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await interaction.response.defer(thinking=True)
    user = get_bg_user()
    task_name = f"AetherTD_Launch_{user}"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = await asyncio.to_thread(
            subprocess.run,
            ["schtasks", "/run", "/tn", task_name],
            capture_output=True,
            text=True,
            timeout=5,
            errors="replace",
            creationflags=creationflags,
        )
        if res.returncode == 0:
            await send_embed(
                interaction,
                "가상 데스크톱 앱 실행 요청",
                f"`{user}` 실행 작업(`{task_name}`)을 호출했습니다.",
                show_stats=False,
                followup=True,
            )
        else:
            msg = (res.stderr or res.stdout or "").strip()[:300]
            await send_embed(
                interaction,
                "가상 앱 실행 실패",
                f"`{msg}`\n먼저 제어 센터의 **'가상 앱 켜기'**를 관리자 권한으로 한 번 실행해 작업을 등록해 주세요.",
                color=WARN_COLOR,
                show_stats=False,
                followup=True,
            )
    except Exception as e:
        await send_embed(interaction, "가상 앱 실행 오류", f"`{e}`", color=ERROR_COLOR, show_stats=False, followup=True)


@bot.tree.command(name="로그", description="가상 데스크톱 최근 로그를 가져옵니다.")
@app_commands.describe(줄수="표시할 최근 줄 수 (1~40, 기본 15)")
async def cmd_log(interaction: discord.Interaction, 줄수: int = 15) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    n = max(1, min(40, 줄수))
    log_file = IPC_DIR / f"log_{user}.txt"
    raw = read_text_shared(log_file)
    if not raw.strip():
        await send_embed(interaction, "최근 로그", "아직 수신된 로그가 없습니다.", color=WARN_COLOR, show_stats=False, ephemeral=True)
        return
    lines = [l for l in raw.splitlines() if l.strip()]
    tail = "\n".join(lines[-n:])
    if len(tail) > 1800:
        tail = tail[-1800:]
    await send_embed(
        interaction,
        f"최근 로그 ({user}, {len(lines[-n:])}줄)",
        f"```{tail}```",
        show_stats=False,
    )


@bot.tree.command(name="로그검색", description="가상 데스크톱 로그에서 특정 키워드가 포함된 줄만 검색합니다.")
@app_commands.describe(키워드="찾을 단어 (예: 오류, 승리, 패배, 도킹)")
async def cmd_log_search(interaction: discord.Interaction, 키워드: str) -> None:
    if not await check_owner(interaction):
        return
    user = get_bg_user()
    kw = 키워드.strip()
    log_file = IPC_DIR / f"log_{user}.txt"
    raw = read_text_shared(log_file)
    if not raw.strip():
        await send_embed(interaction, "로그 검색", "아직 수신된 로그가 없습니다.", color=WARN_COLOR, show_stats=False, ephemeral=True)
        return
    hits = [l for l in raw.splitlines() if kw.lower() in l.lower()]
    if not hits:
        await send_embed(interaction, "로그 검색 결과", f"`{kw}`이(가) 포함된 줄이 없습니다.", color=WARN_COLOR, show_stats=False, ephemeral=True)
        return
    tail = "\n".join(hits[-20:])
    if len(tail) > 1800:
        tail = tail[-1800:]
    await send_embed(
        interaction,
        f"로그 검색: '{kw}' ({len(hits)}건 중 최근 {min(20, len(hits))}건)",
        f"```{tail}```",
        show_stats=False,
    )


def main() -> None:
    if not acquire_single_instance_lock():
        print(f"[AetherTD Bot {BOT_VERSION}] 이미 다른 bot.py 인스턴스가 실행 중입니다. (중복 실행 방지됨)")
        return
    try:
        bot.run(CFG["bot_token"])
    finally:
        release_single_instance_lock()


if __name__ == "__main__":
    main()
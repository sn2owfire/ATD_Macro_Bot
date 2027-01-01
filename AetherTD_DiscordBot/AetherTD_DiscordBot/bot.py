import asyncio
import csv
import hashlib
import io
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands

BOT_VERSION = "v1.4"
SUPPORT_URL = "https://discord.gg/hzxJ7DKscx"
DEFAULT_UPDATE_URL = "https://raw.githubusercontent.com/sn2owfire/ATD_Macro_Bot/refs/heads/main/AetherTD_DiscordBot/AetherTD_DiscordBot/bot.py"

# AetherTD Studio v8.7 Theme 색상과 동일하게 통일
ACCENT_COLOR = 0x9D7CEF  # Theme.Accent / Theme.Lime
ERROR_COLOR = 0xF47067   # Theme.Red
WARN_COLOR = 0xE3B341    # Theme.Gold

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
BOT_FILE = Path(__file__).resolve()
DOTNET_EPOCH_TICKS = 621355968000000000

CMD_LOCK = asyncio.Lock()


def dotnet_utc_ticks() -> int:
    return int(time.time() * 10_000_000) + DOTNET_EPOCH_TICKS


def ticks_to_age_sec(ticks: int) -> float:
    unix_sec = (ticks - DOTNET_EPOCH_TICKS) / 10_000_000.0
    return max(0.0, time.time() - unix_sec)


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
    use_icon: bool = True,
) -> tuple[discord.Embed, Optional[discord.File]]:
    """AetherTD Studio v8.7 SendDiscordWebhookRaw와 동일한 레이아웃·색상·푸터 규격."""
    unix_ts = int(time.time())
    lines = [f"> ## **[서포트 서버]({SUPPORT_URL})**"]
    if body:
        lines.append("")
        lines.append(body)

    uptime = "00:00:00"
    w = 0
    l = 0
    if status_info and status_info.get("exists"):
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
        icon_p = find_icon_path(status_info)
        if icon_p is not None:
            thumb_file = discord.File(str(icon_p), filename="app_icon.png")
            embed.set_thumbnail(url="attachment://app_icon.png")
    return embed, thumb_file


def probe_three_state(user: str) -> tuple[str, str, str]:
    """qwinsta + tasklist /V /FO CSV 파싱으로 DOMAIN\\user 형식에서도 정확히 감지."""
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
            # CSV 컬럼: Image Name, PID, Session Name, Session#, Mem Usage, Status, User Name, CPU Time, Window Title
            if len(row) < 7:
                continue
            img = row[0].strip().lower()
            proc_user = row[6].strip().lower()
            # "COMPUTER\AetherBG" 또는 "AetherBG" 모두 일치 처리
            short_user = proc_user.split("\\")[-1] if "\\" in proc_user else proc_user
            if user_low and (short_user == user_low or proc_user.endswith(f"\\{user_low}")):
                if "aethertd_studio.exe" in img:
                    app_on = "실행 중"
                elif "robloxplayerbeta" in img:
                    rbx_on = "실행 중"
    except Exception:
        pass

    return sess, app_on, rbx_on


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


def fetch_remote_bot_code(url: str) -> str:
    req = urllib.request.Request(
        url + ("&" if "?" in url else "?") + f"t={int(time.time())}",
        headers={"User-Agent": "AetherTD-DiscordBot-Updater"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read().decode("utf-8-sig")


def restart_self_detached() -> None:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    cmd = [sys.executable, str(BOT_FILE)]
    subprocess.Popen(cmd, cwd=str(BASE_DIR), creationflags=creationflags)
    os._exit(0)


CFG = load_config()
IPC_DIR = Path(CFG["ipc_dir"])
BG_USER = CFG["bg_user"]
MAIN_USER = CFG["main_user"]
ALLOWED_ID = CFG["allowed_user_id"]
UPDATE_URL = CFG["update_url"]


class AetherBot(discord.Client):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self) -> None:
        gid = CFG["guild_id"]
        if gid > 0:
            guild = discord.Object(id=gid)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            self.tree.clear_commands(guild=None)
            await self.tree.sync()
            print(f"[AetherTD Bot {BOT_VERSION}] 서버({gid}) 슬래시 명령어 동기화 완료 (전역 중복 정리됨)")
        else:
            await self.tree.sync()
            print(f"[AetherTD Bot {BOT_VERSION}] 전역 슬래시 명령어 동기화 완료 (반영까지 수 분 소요될 수 있음)")


bot = AetherBot()


async def send_embed(
    interaction: discord.Interaction,
    title: str,
    body: str = "",
    color: int = ACCENT_COLOR,
    status_info: Optional[dict] = None,
    ephemeral: bool = False,
    followup: bool = False,
    extra_file: Optional[discord.File] = None,
    image_filename: Optional[str] = None,
    view: Optional[discord.ui.View] = None,
) -> None:
    if status_info is None:
        status_info = parse_status(IPC_DIR, BG_USER)
    embed, icon_file = make_aether_embed(
        title=title,
        body=body,
        color=color,
        status_info=status_info,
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
    bg = parse_status(IPC_DIR, BG_USER)
    want_file = IPC_DIR / "want_thumb.txt"
    thumb_file = IPC_DIR / f"thumb_{BG_USER}.jpg"
    before_mtime = thumb_file.stat().st_mtime if thumb_file.exists() else 0.0
    try:
        atomic_write_text(want_file, str(dotnet_utc_ticks()))
    except Exception as e:
        await send_embed(interaction, "캡처 요청 실패", f"`{e}`", color=ERROR_COLOR, status_info=bg, followup=True)
        return

    updated = False
    for sec in range(1, 15):
        await asyncio.sleep(1.0)
        # want_thumb.txt는 10초 유효하므로 4초마다 하트비트 갱신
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
        fname = f"{BG_USER}.jpg"
        await send_embed(
            interaction,
            f"가상 데스크톱 화면 ({BG_USER})",
            note,
            color=ACCENT_COLOR if updated else WARN_COLOR,
            status_info=bg,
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
) -> None:
    await interaction.response.defer(thinking=True)
    bg = parse_status(IPC_DIR, BG_USER)
    _, ack = await send_cmd_and_wait_ack(
        IPC_DIR,
        BG_USER,
        cmd,
        arg=arg,
        wait_ack=wait_ack and bg.get("online", False),
    )
    ack_line = format_ack_line(ack, offline=not bg.get("online", False)) if wait_ack else "**응답:** 종료/재시작 명령이라 ACK를 대기하지 않습니다."
    final_color = color
    if ack is not None and not ack["ok"]:
        final_color = ERROR_COLOR
    elif wait_ack and ack is None and bg.get("online", False):
        final_color = WARN_COLOR
    bg_after = parse_status(IPC_DIR, BG_USER)
    await send_embed(
        interaction,
        title,
        f"{sent_desc}\n{ack_line}",
        color=final_color,
        status_info=bg_after if bg_after.get("exists") else bg,
        followup=True,
    )


class StatusControlView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=300)

    async def _guard(self, interaction: discord.Interaction) -> bool:
        return await check_owner(interaction)

    @discord.ui.button(label="스샷", style=discord.ButtonStyle.secondary, emoji="📷")
    async def btn_shot(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        await interaction.response.defer(thinking=True)
        await capture_screenshot_embed(interaction)

    @discord.ui.button(label="도크", style=discord.ButtonStyle.secondary, emoji="🧲")
    async def btn_dock(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        await run_simple_remote_cmd(
            interaction, "AUTO_DOCK", "Roblox 자동 도크", f"`{BG_USER}`에 자동 도킹 명령(`AUTO_DOCK`)을 보냈습니다."
        )

    @discord.ui.button(label="일시정지", style=discord.ButtonStyle.primary, emoji="⏯️")
    async def btn_pause(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        await run_simple_remote_cmd(
            interaction, "PAUSE", "AetherTD 일시정지/재개", f"`{BG_USER}`에 일시정지/재개 명령(`PAUSE`)을 보냈습니다."
        )

    @discord.ui.button(label="중지", style=discord.ButtonStyle.secondary, emoji="⏹️")
    async def btn_stop(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        await run_simple_remote_cmd(
            interaction, "STOP", "AetherTD 매크로 중지", f"`{BG_USER}`에 중지 명령(`STOP`)을 보냈습니다."
        )

    @discord.ui.button(label="긴급정지", style=discord.ButtonStyle.danger, emoji="🚨")
    async def btn_panic(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        await run_simple_remote_cmd(
            interaction, "PANIC", "AetherTD 긴급 정지 (F9)", f"`{BG_USER}`에 비상 정지 명령(`PANIC`)을 보냈습니다.", color=ERROR_COLOR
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
    bg = parse_status(IPC_DIR, BG_USER)
    cur = current.lower()
    names = [m for m in get_available_maps(bg) if cur in m.lower()]
    return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names[:25]]


@bot.event
async def on_ready() -> None:
    print(f"[AetherTD Bot {BOT_VERSION}] 로그인 완료: {bot.user} | 대상 계정: {BG_USER}")


@bot.tree.command(name="버전", description="현재 봇 버전과 연동된 ATDS 버전을 확인합니다.")
async def cmd_version(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    bg = parse_status(IPC_DIR, BG_USER)
    app_ver = bg.get("version", "오프라인") if bg.get("exists") else "미감지"
    await send_embed(
        interaction,
        "AetherTD 봇 버전 정보",
        f"**봇 버전:** `{BOT_VERSION}`\n**대상 ATDS 버전:** `{app_ver}`\n**업데이트 주소:** {UPDATE_URL}",
        status_info=bg,
        ephemeral=True,
    )


@bot.tree.command(name="업데이트", description="GitHub에서 최신 bot.py를 받아와 설정(config.json) 유지 후 재시작합니다.")
async def cmd_update(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await interaction.response.defer(thinking=True)
    try:
        new_code = await asyncio.to_thread(fetch_remote_bot_code, UPDATE_URL)
    except Exception as e:
        await send_embed(interaction, "업데이트 실패", f"다운로드 실패: `{e}`", color=ERROR_COLOR, followup=True)
        return

    if not new_code.strip() or "discord" not in new_code or "AetherBot" not in new_code:
        await send_embed(
            interaction,
            "업데이트 취소",
            "받은 파일이 정상 `bot.py`가 아니라 업데이트를 취소했습니다.",
            color=WARN_COLOR,
            followup=True,
        )
        return

    try:
        compile(new_code, "bot.py", "exec")
    except SyntaxError as e:
        await send_embed(
            interaction,
            "업데이트 취소",
            f"문법 오류가 있어 업데이트를 취소했습니다: `{e}`",
            color=ERROR_COLOR,
            followup=True,
        )
        return

    cur_code = read_text_shared(BOT_FILE)
    cur_hash = hashlib.sha256(cur_code.replace("\r\n", "\n").encode("utf-8")).hexdigest()
    new_hash = hashlib.sha256(new_code.replace("\r\n", "\n").encode("utf-8")).hexdigest()
    if cur_hash == new_hash:
        await send_embed(
            interaction,
            "최신 버전 확인",
            f"이미 최신 버전입니다 (`{BOT_VERSION}`).",
            followup=True,
        )
        return

    try:
        bak = BOT_FILE.with_suffix(".py.bak")
        atomic_write_text(bak, cur_code)
        atomic_write_text(BOT_FILE, new_code)
    except Exception as e:
        await send_embed(interaction, "업데이트 실패", f"파일 교체 실패: `{e}`", color=ERROR_COLOR, followup=True)
        return

    await send_embed(
        interaction,
        "AetherTD 봇 업데이트 완료",
        "`config.json` 설정을 유지한 채 `bot.py`를 교체했습니다.\n잠시 후 자동으로 재시작합니다.",
        followup=True,
    )
    await asyncio.sleep(1.5)
    restart_self_detached()


@bot.tree.command(name="봇재시작", description="현재 디스코드 봇 프로세스를 재시작합니다.")
async def cmd_restart_bot(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await send_embed(interaction, "AetherTD 봇 재시작", "봇 프로세스를 다시 시작합니다...")
    await asyncio.sleep(1.5)
    restart_self_detached()


@bot.tree.command(name="상태", description="가상 데스크톱 및 메인 컴퓨터 상태를 확인하고 빠른 제어 버튼을 표시합니다.")
async def cmd_status(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await interaction.response.defer(thinking=True)
    bg = parse_status(IPC_DIR, BG_USER)
    mc = parse_status(IPC_DIR, MAIN_USER) if MAIN_USER else {"exists": False}
    sess, app_on, rbx_on = await asyncio.to_thread(probe_three_state, BG_USER)
    if bg.get("online"):
        app_on = "실행 중"

    parts = [
        f"**대상 계정:** `{BG_USER}`  •  세션: **{sess}** / 앱: **{app_on}** / Roblox: **{rbx_on}**"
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
            f"**메인 컴퓨터 ({MAIN_USER}):** {mc_state} (`{mc['version']}`) — 승 {mc['wins']} / 패 {mc['losses']}{ver_warn}"
        )

    await send_embed(
        interaction,
        "AetherTD 상태 모니터",
        "\n\n".join(parts),
        color=ACCENT_COLOR if bg.get("online") else ERROR_COLOR,
        status_info=bg,
        followup=True,
        view=StatusControlView(),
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
        await send_embed(interaction, "오토 목록", "오토 폴더가 아직 없습니다.", color=WARN_COLOR, ephemeral=True)
        return
    files = sorted(p.stem for p in autos_dir.glob("*.atd"))
    if not files:
        await send_embed(interaction, "오토 목록", "저장된 오토 파일(`.atd`)이 없습니다.", color=WARN_COLOR, ephemeral=True)
        return
    text = "\n".join(f"• `{name}`" for name in files[:30])
    if len(files) > 30:
        text += f"\n… 외 {len(files) - 30}개"
    await send_embed(interaction, f"저장된 오토 목록 ({len(files)}개)", text)


@bot.tree.command(name="시작", description="가상 데스크톱에서 매크로를 시작합니다. (오토명 입력 시 전송 후 실행)")
@app_commands.describe(오토명="메인 컴퓨터 autos 폴더에 있는 .atd 파일 이름(확장자 제외, 선택)")
@app_commands.autocomplete(오토명=auto_name_autocomplete)
async def cmd_start(interaction: discord.Interaction, 오토명: Optional[str] = None) -> None:
    if not await check_owner(interaction):
        return
    if 오토명:
        name = 오토명.strip()
        src = get_autos_dir() / f"{name}.atd"
        if not src.exists():
            await send_embed(
                interaction,
                "오토 파일 없음",
                f"`{name}.atd` 파일을 찾을 수 없습니다. `/오토목록`으로 이름을 확인하세요.",
                color=WARN_COLOR,
                ephemeral=True,
            )
            return
        content = read_text_shared(src)
        atomic_write_text(IPC_DIR / f"auto_push_{BG_USER}.atd", content)
        await run_simple_remote_cmd(
            interaction,
            "START_AUTO",
            "AetherTD 매크로 원격 시작",
            f"오토 **`{name}`** 전송 후 `{BG_USER}`에서 실행 명령(`START_AUTO`)을 보냈습니다.",
            arg=name,
        )
    else:
        await run_simple_remote_cmd(
            interaction,
            "START",
            "AetherTD 매크로 원격 시작",
            f"`{BG_USER}`에 시작 명령(`START`)을 보냈습니다.",
        )


@bot.tree.command(name="오토전송", description="매크로를 시작하지 않고 오토 파일(.atd)만 가상 데스크톱에 적용합니다.")
@app_commands.describe(오토명="메인 컴퓨터 autos 폴더에 있는 .atd 파일 이름(확장자 제외)")
@app_commands.autocomplete(오토명=auto_name_autocomplete)
async def cmd_push_auto(interaction: discord.Interaction, 오토명: str) -> None:
    if not await check_owner(interaction):
        return
    name = 오토명.strip()
    src = get_autos_dir() / f"{name}.atd"
    if not src.exists():
        await send_embed(
            interaction,
            "오토 파일 없음",
            f"`{name}.atd` 파일을 찾을 수 없습니다. `/오토목록`으로 이름을 확인하세요.",
            color=WARN_COLOR,
            ephemeral=True,
        )
        return
    content = read_text_shared(src)
    atomic_write_text(IPC_DIR / f"auto_push_{BG_USER}.atd", content)
    await run_simple_remote_cmd(
        interaction,
        "PUSH_AUTO",
        "오토 파일 원격 전송",
        f"오토 **`{name}`**을 `{BG_USER}`에 적용합니다 (`PUSH_AUTO`).",
        arg=name,
    )


@bot.tree.command(name="맵변경", description="가상 데스크톱의 선택 맵을 변경합니다.")
@app_commands.describe(맵="변경할 맵 이름")
@app_commands.autocomplete(맵=map_name_autocomplete)
async def cmd_set_map(interaction: discord.Interaction, 맵: str) -> None:
    if not await check_owner(interaction):
        return
    await run_simple_remote_cmd(
        interaction,
        "SET_MAP",
        "맵 원격 변경",
        f"`{BG_USER}`의 맵을 **`{맵.strip()}`**(으)로 변경합니다 (`SET_MAP`).",
        arg=맵.strip(),
    )


@bot.tree.command(name="중지", description="가상 데스크톱 매크로를 중지합니다.")
async def cmd_stop(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await run_simple_remote_cmd(
        interaction,
        "STOP",
        "AetherTD 매크로 중지",
        f"`{BG_USER}`에 중지 명령(`STOP`)을 보냈습니다.",
    )


@bot.tree.command(name="일시정지", description="가상 데스크톱 매크로를 일시정지/재개합니다.")
async def cmd_pause(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await run_simple_remote_cmd(
        interaction,
        "PAUSE",
        "AetherTD 일시정지/재개",
        f"`{BG_USER}`에 일시정지/재개 명령(`PAUSE`)을 보냈습니다.",
    )


@bot.tree.command(name="긴급정지", description="가상 데스크톱 매크로를 즉시 비상 정지(F9)합니다.")
async def cmd_panic(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await run_simple_remote_cmd(
        interaction,
        "PANIC",
        "AetherTD 긴급 정지 (F9)",
        f"`{BG_USER}`에 비상 정지 명령(`PANIC`)을 보냈습니다.",
        color=ERROR_COLOR,
    )


@bot.tree.command(name="도크", description="가상 데스크톱에서 Roblox 자동 도킹을 실행합니다.")
async def cmd_dock(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await run_simple_remote_cmd(
        interaction,
        "AUTO_DOCK",
        "Roblox 자동 도크",
        f"`{BG_USER}`에 자동 도킹 명령(`AUTO_DOCK`)을 보냈습니다.",
    )


@bot.tree.command(name="로블록스재실행", description="가상 데스크톱의 Roblox를 재실행합니다.")
async def cmd_restart_rbx(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await run_simple_remote_cmd(
        interaction,
        "RESTART_ROBLOX",
        "Roblox 재실행",
        f"`{BG_USER}`에 Roblox 재실행 명령(`RESTART_ROBLOX`)을 보냈습니다.",
        color=WARN_COLOR,
    )


@bot.tree.command(name="로블록스종료", description="가상 데스크톱의 Roblox 프로세스를 종료합니다.")
async def cmd_close_rbx(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await run_simple_remote_cmd(
        interaction,
        "CLOSE_ROBLOX",
        "Roblox 종료",
        f"`{BG_USER}`에 Roblox 종료 명령(`CLOSE_ROBLOX`)을 보냈습니다.",
        color=WARN_COLOR,
    )


@bot.tree.command(name="앱재실행", description="가상 데스크톱의 AetherTD_Studio.exe를 재실행합니다.")
async def cmd_restart_app(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await run_simple_remote_cmd(
        interaction,
        "RESTART_APP",
        "가상 데스크톱 앱 재실행",
        f"`{BG_USER}`의 `AetherTD_Studio.exe` 재실행 명령(`RESTART_APP`)을 보냈습니다.",
        color=WARN_COLOR,
        wait_ack=False,
    )


@bot.tree.command(name="앱종료", description="가상 데스크톱의 AetherTD_Studio.exe를 종료합니다.")
async def cmd_exit_app(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await run_simple_remote_cmd(
        interaction,
        "EXIT_APP",
        "가상 데스크톱 앱 종료",
        f"`{BG_USER}`의 `AetherTD_Studio.exe` 종료 명령(`EXIT_APP`)을 보냈습니다.",
        color=ERROR_COLOR,
        wait_ack=False,
    )


@bot.tree.command(name="가상앱켜기", description="가상 데스크톱의 AetherTD_Studio.exe 실행 작업을 호출합니다.")
async def cmd_launch_bg(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await interaction.response.defer(thinking=True)
    task_name = f"AetherTD_Launch_{BG_USER}"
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
                f"`{BG_USER}` 실행 작업(`{task_name}`)을 호출했습니다.",
                followup=True,
            )
        else:
            msg = (res.stderr or res.stdout or "").strip()[:300]
            await send_embed(
                interaction,
                "가상 앱 실행 실패",
                f"`{msg}`\n먼저 제어 센터의 **'가상 앱 켜기'**를 관리자 권한으로 한 번 실행해 작업을 등록해 주세요.",
                color=WARN_COLOR,
                followup=True,
            )
    except Exception as e:
        await send_embed(interaction, "가상 앱 실행 오류", f"`{e}`", color=ERROR_COLOR, followup=True)


@bot.tree.command(name="로그", description="가상 데스크톱 최근 로그를 가져옵니다.")
@app_commands.describe(줄수="표시할 최근 줄 수 (1~40, 기본 15)")
async def cmd_log(interaction: discord.Interaction, 줄수: int = 15) -> None:
    if not await check_owner(interaction):
        return
    bg = parse_status(IPC_DIR, BG_USER)
    n = max(1, min(40, 줄수))
    log_file = IPC_DIR / f"log_{BG_USER}.txt"
    raw = read_text_shared(log_file)
    if not raw.strip():
        await send_embed(interaction, "최근 로그", "아직 수신된 로그가 없습니다.", color=WARN_COLOR, status_info=bg, ephemeral=True)
        return
    lines = [l for l in raw.splitlines() if l.strip()]
    tail = "\n".join(lines[-n:])
    if len(tail) > 1800:
        tail = tail[-1800:]
    await send_embed(
        interaction,
        f"최근 로그 ({BG_USER}, {len(lines[-n:])}줄)",
        f"```{tail}```",
        status_info=bg,
    )


def main() -> None:
    bot.run(CFG["bot_token"])


if __name__ == "__main__":
    main()
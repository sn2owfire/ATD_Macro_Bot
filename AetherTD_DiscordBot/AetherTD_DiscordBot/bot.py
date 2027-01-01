import asyncio
import hashlib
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

BOT_VERSION = "v1.3"
SUPPORT_URL = "https://discord.gg/hzxJ7DKscx"
DEFAULT_UPDATE_URL = "https://raw.githubusercontent.com/sn2owfire/ATD_Macro_Bot/refs/heads/main/AetherTD_DiscordBot/AetherTD_DiscordBot/bot.py"

ACCENT_COLOR = 0x9D7CEF
ERROR_COLOR = 0xE74C3C
WARN_COLOR = 0xF1C40F

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
BOT_FILE = Path(__file__).resolve()
DOTNET_EPOCH_TICKS = 621355968000000000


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


def find_icon_path() -> Optional[Path]:
    appdata = os.environ.get("APPDATA", "")
    candidates = [
        BASE_DIR / "app_icon.png",
        Path(appdata) / "AetherTD_Studio" / "data" / "app_icon.png",
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def send_remote_cmd(ipc_dir: Path, target_user: str, cmd: str, arg: str = "") -> None:
    cmd_file = ipc_dir / f"cmd_{target_user}.txt"
    payload = f"{dotnet_utc_ticks()}|{cmd}|{arg}"
    atomic_write_text(cmd_file, payload)


def parse_status(ipc_dir: Path, user: str) -> dict:
    p = ipc_dir / f"status_{user}.txt"
    raw = read_text_shared(p).strip()
    if not raw:
        return {"exists": False, "user": user}
    parts = raw.split("|")
    if len(parts) < 8:
        return {"exists": False, "user": user}
    try:
        ticks = int(parts[0])
    except ValueError:
        return {"exists": False, "user": user}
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
        "last_log": parts[13] if len(parts) > 13 else "",
        "res": parts[14] if len(parts) > 14 else "",
        "dpi": parts[15] if len(parts) > 15 else "",
    }


def make_aether_embed(
    title: str,
    body: str = "",
    color: int = ACCENT_COLOR,
    status_info: Optional[dict] = None,
    use_icon: bool = True,
) -> tuple[discord.Embed, Optional[discord.File]]:
    unix_ts = int(time.time())
    lines = [f"> ## **[서포트 서버]({SUPPORT_URL})**"]
    if body:
        lines.append("")
        lines.append(body)

    if status_info and status_info.get("exists"):
        w = int(status_info["wins"]) if str(status_info["wins"]).isdigit() else 0
        l = int(status_info["losses"]) if str(status_info["losses"]).isdigit() else 0
        lines.append("")
        lines.append(f"**실행 시간:** {status_info.get('uptime', '00:00:00')}")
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
        icon_p = find_icon_path()
        if icon_p is not None:
            thumb_file = discord.File(str(icon_p), filename="app_icon.png")
            embed.set_thumbnail(url="attachment://app_icon.png")
    return embed, thumb_file


def probe_three_state(user: str) -> tuple[str, str, str]:
    sess = "확인 불가"
    app_on = "꺼짐"
    rbx_on = "꺼짐"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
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
            if user.lower() in line.lower():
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
            ["tasklist", "/FI", f"USERNAME eq {user}", "/NH"],
            capture_output=True,
            text=True,
            timeout=3,
            errors="replace",
            creationflags=creationflags,
        )
        tout = (t.stdout or "").lower()
        app_on = "실행 중" if "aethertd_studio.exe" in tout else "꺼짐"
        rbx_on = "실행 중" if "robloxplayerbeta" in tout else "꺼짐"
    except Exception:
        pass

    return sess, app_on, rbx_on


def get_autos_dir() -> Path:
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / "AetherTD_Studio" / "autos"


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
) -> None:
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

    kwargs = {"embed": embed}
    if files:
        kwargs["files"] = files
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


@bot.event
async def on_ready() -> None:
    print(f"[AetherTD Bot {BOT_VERSION}] 로그인 완료: {bot.user} | 대상 계정: {BG_USER}")


@bot.tree.command(name="버전", description="현재 봇 버전과 업데이트 주소를 확인합니다.")
async def cmd_version(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await send_embed(
        interaction,
        "AetherTD 봇 버전 정보",
        f"**현재 버전:** `{BOT_VERSION}`\n**업데이트 주소:** {UPDATE_URL}",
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


@bot.tree.command(name="상태", description="가상 데스크톱 및 메인 컴퓨터 상태를 확인합니다.")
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
            f"**메모리:** {bg['ram_mb']} MB"
        )
        if bg.get("last_log"):
            parts.append(f"**최근 로그:** `{bg['last_log'][:180]}`")
    else:
        parts.append("아직 상태 파일이 없습니다. 가상 데스크톱 앱을 한 번 실행해 주세요.")

    if mc.get("exists"):
        mc_state = "온라인" if mc["online"] else f"{int(mc['age'])}초 전"
        parts.append(
            f"**메인 컴퓨터 ({MAIN_USER}):** {mc_state} (`{mc['version']}`) — 승 {mc['wins']} / 패 {mc['losses']}"
        )

    await send_embed(
        interaction,
        "AetherTD 상태 모니터",
        "\n\n".join(parts),
        color=ACCENT_COLOR if bg.get("online") else ERROR_COLOR,
        status_info=bg,
        followup=True,
    )


@bot.tree.command(name="스샷", description="가상 데스크톱 화면을 캡처해 전송합니다.")
async def cmd_screenshot(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    await interaction.response.defer(thinking=True)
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
    for _ in range(12):
        await asyncio.sleep(1.0)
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
    await send_embed(interaction, f"저장된 오토 목록 ({len(files)}개)", text)


@bot.tree.command(name="시작", description="가상 데스크톱에서 매크로를 시작합니다. (오토명 입력 시 전송 후 실행)")
@app_commands.describe(오토명="메인 컴퓨터 autos 폴더에 있는 .atd 파일 이름(확장자 제외, 선택)")
async def cmd_start(interaction: discord.Interaction, 오토명: Optional[str] = None) -> None:
    if not await check_owner(interaction):
        return
    bg = parse_status(IPC_DIR, BG_USER)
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
        send_remote_cmd(IPC_DIR, BG_USER, "START_AUTO", name)
        await send_embed(
            interaction,
            "AetherTD 매크로 원격 시작",
            f"오토 **`{name}`** 전송 후 `{BG_USER}`에서 실행 명령(`START_AUTO`)을 보냈습니다.",
            status_info=bg,
        )
    else:
        send_remote_cmd(IPC_DIR, BG_USER, "START", "")
        await send_embed(
            interaction,
            "AetherTD 매크로 원격 시작",
            f"`{BG_USER}`에 시작 명령(`START`)을 보냈습니다.",
            status_info=bg,
        )


@bot.tree.command(name="중지", description="가상 데스크톱 매크로를 중지합니다.")
async def cmd_stop(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    bg = parse_status(IPC_DIR, BG_USER)
    send_remote_cmd(IPC_DIR, BG_USER, "STOP", "")
    await send_embed(interaction, "AetherTD 매크로 중지", f"`{BG_USER}`에 중지 명령(`STOP`)을 보냈습니다.", status_info=bg)


@bot.tree.command(name="일시정지", description="가상 데스크톱 매크로를 일시정지/재개합니다.")
async def cmd_pause(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    bg = parse_status(IPC_DIR, BG_USER)
    send_remote_cmd(IPC_DIR, BG_USER, "PAUSE", "")
    await send_embed(interaction, "AetherTD 일시정지/재개", f"`{BG_USER}`에 일시정지/재개 명령(`PAUSE`)을 보냈습니다.", status_info=bg)


@bot.tree.command(name="긴급정지", description="가상 데스크톱 매크로를 즉시 비상 정지(F9)합니다.")
async def cmd_panic(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    bg = parse_status(IPC_DIR, BG_USER)
    send_remote_cmd(IPC_DIR, BG_USER, "PANIC", "")
    await send_embed(
        interaction,
        "AetherTD 긴급 정지 (F9)",
        f"`{BG_USER}`에 비상 정지 명령(`PANIC`)을 보냈습니다.",
        color=ERROR_COLOR,
        status_info=bg,
    )


@bot.tree.command(name="도크", description="가상 데스크톱에서 Roblox 자동 도킹을 실행합니다.")
async def cmd_dock(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    bg = parse_status(IPC_DIR, BG_USER)
    send_remote_cmd(IPC_DIR, BG_USER, "AUTO_DOCK", "")
    await send_embed(interaction, "Roblox 자동 도크", f"`{BG_USER}`에 자동 도킹 명령(`AUTO_DOCK`)을 보냈습니다.", status_info=bg)


@bot.tree.command(name="로블록스재실행", description="가상 데스크톱의 Roblox를 재실행합니다.")
async def cmd_restart_rbx(interaction: discord.Interaction) -> None:
    if not await check_owner(interaction):
        return
    bg = parse_status(IPC_DIR, BG_USER)
    send_remote_cmd(IPC_DIR, BG_USER, "RESTART_ROBLOX", "")
    await send_embed(interaction, "Roblox 재실행", f"`{BG_USER}`에 Roblox 재실행 명령을 보냈습니다.", color=WARN_COLOR, status_info=bg)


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
        await send_embed(interaction, "최근 로그", "아직 수신된 로그가 없습니다.", color=WARN_COLOR, ephemeral=True)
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

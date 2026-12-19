"""The single `ponte` command: login, serve, token, and transparent Claude wrapper."""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
import urllib.parse
import webbrowser

from . import __version__
from .app import GatewayRuntime, create_app
from .auth.oauth import endpoint_is_loopback, run_login_flow
from .auth.token_store import CredentialStore
from .config import ConfigStore
from .errors import ConfigError
from .gateway_token import get_or_create_gateway_token
from .launcher import GatewayLaunchError, gateway_health, run_claude_subprocess
from .paths import ponte_home
from .security import atomic_write_text
from .update import UpdateError, update_checkout

MAIN_HELP = """\
ponte — Ponte local gateway

Kullanım:
  ponte login openai [--callback-port PORT] [--timeout SANİYE] [--no-browser]
  ponte serve [--port PORT] [--log-level LEVEL]
  ponte stop
  ponte update
  ponte token
  ponte [--openai | --deepseek] [claude args...]
  ponte --help

Sağlayıcı seçilmediyse config.toml içindeki default_provider kullanılır.
Çalışan bir Claude oturumunun ortamına yalnızca alt süreç için gateway
değişkenleri eklenir; sistemdeki orijinal claude binary'si değiştirilmez.
"""


def _login_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ponte login")
    parser.add_argument("provider", choices=["openai"], help="OAuth sağlayıcısı")
    parser.add_argument("--callback-port", type=int, default=None)
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument(
        "--skip-endpoint-check",
        action="store_true",
        help="Resmi OIDC uç nokta kontrolünü atla (yalnızca geliştirme).",
    )
    parser.add_argument(
        "--new-registration",
        action="store_true",
        help="Kayıtlı client_id'yi kullanmak yerine yeni dinamik kayıt başlat.",
    )
    return parser


def _serve_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ponte serve")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--log-level", default="info")
    return parser


def _gateway_pid_path():
    return ponte_home() / "gateway.pid"


def _process_is_ponte_gateway(pid: int) -> bool:
    """Best-effort check that a PID is our gateway, not a reused number."""

    if os.name != "posix":
        return True
    try:
        command = subprocess.check_output(
            ["ps", "-p", str(pid), "-o", "command="],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return False
    lowered = command.lower()
    return "ponte" in lowered and "serve" in lowered


def _gateway_base(config, port: int) -> str:
    host = config.gateway.host
    if host == "::1":
        host = "[::1]"
    return f"http://{host}:{port}"


def _print_login_message(url: str, *, no_browser: bool) -> bool:
    parsed = urllib.parse.urlparse(url)
    has_id_hint = "id_token_hint" in urllib.parse.parse_qs(parsed.query)
    if not has_id_hint:
        print("Tarayıcıda şu adresi açın:\n")
        print(url)
        print()
    else:
        # Do not print authorization URLs carrying an id_token_hint.
        print("OpenAI hesap girişi sistem tarayıcınızda açılıyor...")
    if no_browser:
        print("Tarayıcı açma atlandı; adres yalnızca giriş ipucu içermiyorsa yukarıda.")
        return False
    try:
        return bool(webbrowser.open(url))
    except Exception:  # noqa: BLE001 - browser opener is an external boundary
        return False


def command_login(args: list[str]) -> int:
    ns = _login_parser().parse_args(args)
    try:
        config_store = ConfigStore()
        config = config_store.get()
        store = CredentialStore()

        def browser_open(url: str) -> bool:
            return _print_login_message(url, no_browser=ns.no_browser)

        print("OpenAI Sign in with ChatGPT — Ponte yerel giriş akışı başlatılıyor.")
        print("İzin istenirken 'chatgpt.tokens.use.direct' kapsamına onay verin.")
        record = run_login_flow(
            config,
            store,
            browser_open=browser_open,
            callback_port=ns.callback_port,
            timeout=ns.timeout,
            verify_endpoints=not ns.skip_endpoint_check,
            force_new_registration=ns.new_registration,
        )
    except Exception as exc:  # noqa: BLE001 - CLI boundary: print one safe line, never a traceback/token
        print(f"Hata: {exc}", file=sys.stderr)
        return 1
    who = record.email or record.subject or "ChatGPT hesabı"
    print(f"OpenAI oturumu açıldı: {who}")
    print("Token'lar yerel, sahibi-dışındakilere kapalı dosyada saklandı.")
    return 0


def command_serve(args: list[str]) -> int:
    ns = _serve_parser().parse_args(args)
    try:
        config_store = ConfigStore()
        runtime = GatewayRuntime(config_store=config_store)
        config = runtime.config()
        if not endpoint_is_loopback(config.gateway.host):
            print(
                "Hata: Ponte yalnızca loopback adresinde düz HTTP sunar. "
                "127.0.0.1 kullanın. Loopback dışı erişim için HTTPS sonlandıran ayrı bir ters vekil gerekir.",
                file=sys.stderr,
            )
            return 2
        port = ns.port if ns.port is not None else config.gateway.port
        if not 1 <= port <= 65535:
            print("Hata: Port 1..65535 aralığında olmalı.", file=sys.stderr)
            return 2
        base_url = _gateway_base(config, port)
        if gateway_health(base_url) is not None:
            print(
                f"Ponte gateway zaten çalışıyor: {base_url}. "
                "İkinci bir sunucu başlatılmadı. Mevcut sunucuyu durdurmak için "
                "`ponte stop` çalıştırın.",
                file=sys.stderr,
            )
            return 1
        token = runtime.token(config)
        del token  # create the persistent credential without printing it here
        app = create_app(runtime)
        print(f"Ponte gateway: http://{config.gateway.host}:{port}")
        print(
            f"Gateway token dosyası: {ponte_home() / 'gateway-token'} (yazdırmak için: ponte token)"
        )
        import uvicorn

        pid_path = _gateway_pid_path()
        atomic_write_text(pid_path, f"{os.getpid()}\n")
        try:
            uvicorn.run(app, host=config.gateway.host, port=port, log_level=ns.log_level)
        finally:
            try:
                if pid_path.exists() and pid_path.read_text().strip() == str(os.getpid()):
                    pid_path.unlink()
            except OSError:
                pass
        return 0
    except (ConfigError, OSError) as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        return 1


def command_token() -> int:
    try:
        config = ConfigStore().get()
        print(get_or_create_gateway_token(config))
        return 0
    except (ConfigError, OSError) as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        return 1


def command_stop(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="ponte stop")
    parser.parse_args(args)
    pid_path = _gateway_pid_path()
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
    except FileNotFoundError:
        print("Ponte gateway çalışmıyor (pid dosyası yok).")
        return 0
    except (OSError, ValueError):
        try:
            pid_path.unlink(missing_ok=True)
        except OSError:
            pass
        print("Ponte gateway çalışmıyor (geçersiz pid dosyası kaldırıldı).")
        return 0
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pid_path.unlink(missing_ok=True)
        print("Ponte gateway zaten çalışmıyor (eski pid dosyası kaldırıldı).")
        return 0
    except PermissionError:
        print(f"Hata: PID {pid} sürecini durdurma izni yok.", file=sys.stderr)
        return 1
    if not _process_is_ponte_gateway(pid):
        print(
            f"Hata: PID {pid} artık bir Ponte gateway sürecine ait görünmüyor. "
            "Yanlış bir süreci durdurmamak için işlem yapılmadı.",
            file=sys.stderr,
        )
        return 1
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pid_path.unlink(missing_ok=True)
        print("Ponte gateway durduruldu.")
        return 0
    except OSError as exc:
        print(f"Hata: Ponte gateway durdurulamadı: {exc}", file=sys.stderr)
        return 1
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        print(
            f"Uyarı: PID {pid} süreci 5 saniye içinde sonlanmadı; hâlâ kapanıyor olabilir.",
            file=sys.stderr,
        )
        return 1
    pid_path.unlink(missing_ok=True)
    print(f"Ponte gateway durduruldu (PID {pid}).")
    return 0


def command_update(args: list[str]) -> int:
    argparse.ArgumentParser(prog="ponte update").parse_args(args)
    try:
        result = update_checkout()
    except UpdateError as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        return 1
    if result.status == "updated":
        print(
            f"Ponte güncellendi: {result.before[:7]} → {result.after[:7]} "
            f"({result.behind} commit, {result.upstream})."
        )
        if result.dependencies_changed:
            print(
                "pyproject.toml değişti; bağımlılıkları yenilemek için klonda "
                "`pipx install --editable . --force` (veya "
                "`uv tool install --editable . --force`) çalıştırın."
            )
        print(
            "Çalışan bir gateway eski kodu kullanmaya devam eder; etkinleştirmek "
            "için `ponte stop` ardından `ponte serve` (veya yeni bir `ponte` oturumu) kullanın."
        )
        return 0
    if result.status == "local-ahead":
        print(
            f"Karşılaştırıldı ({result.upstream}): yerel '{result.branch}' dalı "
            f"{result.ahead} commit ileride; güncelleme yok."
        )
        return 0
    print(f"Ponte güncel: {result.branch} = {result.upstream} ({result.after[:7]}).")
    return 0


def _parse_wrapper_args(args: list[str]) -> tuple[str | None, list[str]]:
    provider: str | None = None
    remaining = list(args)
    while remaining and remaining[0] in {"--openai", "--deepseek"}:
        chosen = remaining.pop(0).removeprefix("--")
        if provider is not None and provider != chosen:
            raise ValueError("--openai ve --deepseek birlikte kullanılamaz")
        provider = chosen
    if remaining and remaining[0] == "--":
        remaining = remaining[1:]
    return provider, remaining


def command_wrapper(args: list[str]) -> int:
    try:
        chosen, claude_args = _parse_wrapper_args(args)
        config_store = ConfigStore()
        config = config_store.get()
        provider = chosen or config.default_provider
        return run_claude_subprocess(
            provider,
            config,
            config_path=config_store.path,
            args=claude_args,
            home=ponte_home(),
        )
    except (GatewayLaunchError, ConfigError, ValueError) as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        return command_wrapper([])
    if args[0] in {"-h", "--help"}:
        print(MAIN_HELP.rstrip())
        return 0
    if args[0] in {"-V", "--version"}:
        print(f"Ponte {__version__}")
        return 0
    if args[0] == "login":
        return command_login(args[1:])
    if args[0] == "serve":
        return command_serve(args[1:])
    if args[0] == "stop":
        return command_stop(args[1:])
    if args[0] == "update":
        return command_update(args[1:])
    if args[0] == "token":
        return command_token()
    return command_wrapper(args)


if __name__ == "__main__":
    raise SystemExit(main())

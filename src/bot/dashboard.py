"""
Rich live dashboard para bots de Polymarket.

USO (integrado en el loop async del bot):

    from src.bot.dashboard import BotDashboard

    dash = BotDashboard("place_45", "BTC 15m Arbitrage", max_markets=3)

    # Al arrancar (dentro del async def run):
    with dash.live_context():
        dash.set_status("ACTIVO")
        dash.update_wallet(usdc=52.17, clob=52.17, kelly=7.83, reserve=36.52)

        while True:
            # ... lógica del bot ...
            dash.update_market(ts=1234, up_ask=0.38, dn_ask=0.63, label="14:30 ET")
            dash.update_cycle(loop_count)
            dash.refresh()    # <-- renderiza una vez al final del ciclo
            await asyncio.sleep(LOOP_INTERVAL)

Si rich no está instalado, todos los métodos son no-op silenciosos.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)

try:
    from rich import box
    from rich.console import Console
    from rich.live import Live
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    RICH_OK = True
except ImportError:
    RICH_OK = False

# ─── Estilos ──────────────────────────────────────────────────────────────────

_KIND_STYLE: dict[str, str] = {
    "buy":    "bold green",
    "sell":   "bold red",
    "redeem": "bold cyan",
    "bail":   "bold yellow",
    "warn":   "yellow",
    "error":  "bold red",
    "info":   "white",
    "skip":   "dim white",
    "kelly":  "bold magenta",
}
# Iconos ASCII-safe (sin emoji) para máxima compatibilidad Windows
_KIND_ICON: dict[str, str] = {
    "buy":    "[+]",
    "sell":   "[-]",
    "redeem": "[R]",
    "bail":   "[!]",
    "warn":   "[?]",
    "error":  "[X]",
    "info":   " · ",
    "skip":   "[>]",
    "kelly":  "[K]",
}

_SUPPRESS_FRAGMENTS = (
    "WS prices:",
    "Exposure limit",
    "Starts in:",
    "skipping",
    "▶ Activo",
    "Book depth",
    "WS book sin datos",
    "MARKET: Bitcoin",
    "Slug: btc-updown",
    "======",
)


# ─── Handler de logging ───────────────────────────────────────────────────────

class DashboardLogHandler(logging.Handler):
    """Captura logs importantes y los muestra como eventos en el dashboard."""

    _LOG_KIND: list[tuple[str, str]] = [
        ("[BUY]",        "buy"),
        ("[BUY FAILED]", "error"),
        ("[SELL]",       "sell"),
        ("[BAIL",        "bail"),
        ("[REDEEM OK]",  "redeem"),
        ("[REDEEM]",     "redeem"),
        ("Kelly",        "kelly"),
        ("ERROR",        "error"),
        ("⚠",            "warn"),
    ]

    def __init__(self, dashboard: "BotDashboard") -> None:
        super().__init__()
        self._dash = dashboard

    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno < logging.INFO:
            return
        msg = record.getMessage()
        for frag in _SUPPRESS_FRAGMENTS:
            if frag in msg:
                return
        kind = "info"
        for frag, k in self._LOG_KIND:
            if frag in msg:
                kind = k
                break
        clean = re.sub(r"\x1b\[[0-9;]*m", "", msg).strip()[:120]
        if clean:
            self._dash.push_event(clean, kind=kind)


# ─── Dashboard principal ──────────────────────────────────────────────────────

class BotDashboard:
    """Dashboard Rich integrado en el loop async del bot."""

    def __init__(
        self,
        bot_name: str = "place_45",
        subtitle: str = "BTC 15m Arbitrage",
        max_markets: int = 3,
        max_events: int = 12,
    ) -> None:
        self.bot_name  = bot_name
        self.subtitle  = subtitle
        self._max_markets = max_markets
        self._lock = threading.Lock()
        self._live: "Live | None" = None
        self._console: "Console | None" = None

        self._state: dict[str, Any] = {
            "status":        "INICIANDO",
            "cycle":         0,
            "uptime_start":  time.time(),
            "wallet":  {"usdc": -1.0, "clob": -1.0, "kelly": 0.0, "reserve": 0.0},
            "markets": {},
            "stats":   {
                "orders_placed": 0, "orders_failed": 0,
                "bails": 0, "redeems": 0, "redeem_failed": 0, "profit_est": 0.0,
            },
            "exposure": {"current": 0, "max": max_markets},
        }
        self._events: deque[tuple[str, str, str]] = deque(maxlen=max_events)

    # ── Context manager ──────────────────────────────────────────────────────

    def live_context(self) -> "Live | _NullCtx":
        """Usar como: with dash.live_context(): ..."""
        if not RICH_OK:
            return _NullCtx()
        # Crear un stream stdout con encoding UTF-8 explícito para evitar
        # el error cp1252 en terminales Windows con caracteres Unicode/box-drawing.
        import io
        import sys as _sys
        try:
            utf8_out = io.TextIOWrapper(
                _sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True
            )
        except AttributeError:
            utf8_out = _sys.stdout
        self._console = Console(
            highlight=False,
            force_terminal=True,
            legacy_windows=False,
            file=utf8_out,
        )
        self._live = Live(
            self._build(),
            console=self._console,
            refresh_per_second=2,
            screen=False,
            transient=False,
            vertical_overflow="visible",
        )
        return self._live

    def refresh(self) -> None:
        """Renderiza el dashboard (llamar al final de cada ciclo del bot)."""
        if self._live is not None:
            try:
                self._live.update(self._build())
            except Exception as exc:
                log.debug("Dashboard refresh error: %s", exc)

    # ── Actualizaciones de estado ────────────────────────────────────────────

    def set_status(self, status: str) -> None:
        with self._lock:
            self._state["status"] = status

    def update_cycle(self, cycle: int) -> None:
        with self._lock:
            self._state["cycle"] = cycle

    def update_wallet(
        self,
        usdc: float = -1.0,
        clob: float = -1.0,
        kelly: float = 0.0,
        reserve: float = 0.0,
    ) -> None:
        with self._lock:
            w = self._state["wallet"]
            if usdc >= 0:   w["usdc"]    = usdc
            if clob >= 0:   w["clob"]    = clob
            if kelly > 0:   w["kelly"]   = kelly
            if reserve > 0: w["reserve"] = reserve

    def update_market(
        self,
        ts: int,
        up_ask: float | None = None,
        dn_ask: float | None = None,
        label: str = "",
        starts_in: int | None = None,
        has_position: bool = False,
    ) -> None:
        with self._lock:
            prev = self._state["markets"].get(ts, {})
            self._state["markets"][ts] = {
                "up_ask":       up_ask if up_ask is not None else prev.get("up_ask"),
                "dn_ask":       dn_ask if dn_ask is not None else prev.get("dn_ask"),
                "label":        label or prev.get("label", str(ts)),
                "starts_in":    starts_in,
                "has_position": has_position,
                "updated_at":   time.time(),
            }

    def remove_market(self, ts: int) -> None:
        with self._lock:
            self._state["markets"].pop(ts, None)

    def update_stats(self, **kwargs: Any) -> None:
        with self._lock:
            self._state["stats"].update(kwargs)

    def update_exposure(self, current: int, max_exp: int | None = None) -> None:
        with self._lock:
            self._state["exposure"]["current"] = current
            if max_exp is not None:
                self._state["exposure"]["max"] = max_exp

    def push_event(self, msg: str, kind: str = "info") -> None:
        ts_str = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            self._events.append((ts_str, msg, kind))

    # ── Renderizado ──────────────────────────────────────────────────────────

    def _snapshot(self) -> tuple[dict, list]:
        with self._lock:
            import copy
            return copy.deepcopy(self._state), list(self._events)

    def _build(self) -> Any:
        if not RICH_OK:
            return ""
        state, events = self._snapshot()

        # ── Header ──────────────────────────────────────────────────────────
        status = state["status"]
        if "ACTIVO" in status.upper():
            s_style, dot = "bold green",  "[bold green]●[/bold green]"
        elif any(x in status.upper() for x in ("ESPERA", "INICI")):
            s_style, dot = "bold yellow", "[bold yellow]●[/bold yellow]"
        else:
            s_style, dot = "bold red",    "[bold red]●[/bold red]"

        ups = int(time.time() - state["uptime_start"])
        h, r = divmod(ups, 3600); m, s = divmod(r, 60)
        uptime = f"{h:02d}:{m:02d}:{s:02d}"

        hdr = Table.grid(expand=True, padding=(0, 1))
        hdr.add_column(ratio=2)
        hdr.add_column(ratio=1, justify="right")
        hdr.add_row(
            Text.from_markup(
                f"[bold cyan]*** {self.bot_name}[/bold cyan]"
                f"[dim]  {self.subtitle}[/dim]"
            ),
            Text.from_markup(
                f"{dot} [{s_style}]{status}[/{s_style}]"
                f"  [dim]ciclo [bold]#{state['cycle']}[/bold]"
                f"  ⏱ {uptime}  {datetime.now().strftime('%H:%M:%S')}[/dim]"
            ),
        )
        header_panel = Panel(hdr, border_style="cyan", padding=(0, 1))

        # ── Wallet + Stats ───────────────────────────────────────────────────
        w  = state["wallet"]
        st = state["stats"]
        wt = Table.grid(padding=(0, 1))
        wt.add_column(style="dim white", no_wrap=True, min_width=10)
        wt.add_column(style="bold yellow", no_wrap=True)

        if w["usdc"] >= 0:          wt.add_row("USDC.e",  f"${w['usdc']:.2f}")
        if w["clob"] >= 0:          wt.add_row("CLOB  ",  f"${w['clob']:.2f}")
        if w.get("kelly", 0) > 0:   wt.add_row("Kelly ",  f"${w['kelly']:.2f}/mkt")
        if w.get("reserve", 0) > 0: wt.add_row("Reserve", f"${w['reserve']:.2f}")
        wt.add_row("", "")

        ok  = f"[bold green]{st['orders_placed']}[/bold green]"
        err = f" [bold red]✗{st['orders_failed']}[/bold red]" if st["orders_failed"] else ""
        rfe = f" [bold red]✗{st['redeem_failed']}[/bold red]" if st["redeem_failed"] else ""
        pnl = st.get("profit_est", 0.0)
        p_s = "bold green" if pnl >= 0 else "bold red"

        wt.add_row("Órdenes",   Text.from_markup(f"{ok}{err}"))
        wt.add_row("Bail-outs", Text.from_markup(f"[yellow]{st['bails']}[/yellow]"))
        wt.add_row("Redeems",   Text.from_markup(f"[cyan]{st['redeems']}[/cyan]{rfe}"))
        if pnl != 0:
            wt.add_row("P&L est.", Text.from_markup(f"[{p_s}]${pnl:+.2f}[/{p_s}]"))

        wallet_panel = Panel(wt, title="[bold yellow]$ Wallet & Stats[/bold yellow]",
                             border_style="yellow")

        # ── Mercados ─────────────────────────────────────────────────────────
        exp = state["exposure"]
        ec  = "red" if exp["current"] >= exp["max"] else "green"
        mt  = Table.grid(padding=(0, 1), expand=True)
        mt.add_column(no_wrap=False)

        markets = state["markets"]
        now_t   = time.time()
        if not markets:
            mt.add_row(Text("Esperando datos de mercado…", style="dim"))
        else:
            for i, (ts, m) in enumerate(sorted(markets.items())):
                if i > 0:
                    mt.add_row(Text("─" * 36, style="dim"))
                up  = m.get("up_ask")
                dn  = m.get("dn_ask")
                lbl = m.get("label") or str(ts)
                sin = m.get("starts_in")
                stale = (now_t - m.get("updated_at", now_t)) > 15

                row = Text()
                row.append(lbl, style="bold white")
                if sin is not None and sin > 0:
                    mm, ss = divmod(sin, 60)
                    row.append(f"  +{mm}m{ss:02d}s", style="dim cyan")
                if stale:
                    row.append("  (stale)", style="dim red")
                row.append("\n")

                if up is not None and dn is not None:
                    total = up + dn
                    if total < 0.92:
                        t_s, t_tag = "bold green",  " <<< OPORTUNIDAD"
                    elif total < 0.97:
                        t_s, t_tag = "bold yellow", " ← cerca"
                    else:
                        t_s, t_tag = "dim white",   ""
                    up_s = "bold green" if up <= 0.45 else ("yellow" if up <= 0.49 else "red")
                    dn_s = "bold green" if dn <= 0.45 else ("yellow" if dn <= 0.49 else "red")
                    bar_len = int(up * 20)
                    bar = "█" * bar_len + "░" * (20 - bar_len)

                    row.append("  UP "); row.append(f"{up:.3f}", style=up_s)
                    row.append("  DN "); row.append(f"{dn:.3f}", style=dn_s)
                    row.append("  S ") ; row.append(f"{total:.3f}", style=t_s)
                    row.append(t_tag, style=t_s)
                    row.append("\n  ")
                    row.append(bar[:bar_len], style=up_s)
                    row.append(bar[bar_len:], style="dim white")
                elif sin is not None and sin > 0:
                    row.append("  pendiente abrir", style="dim")

                if m.get("has_position"):
                    row.append("  [pos activa]", style="bold cyan")

                mt.add_row(row)

        markets_panel = Panel(
            mt,
            title=Text.from_markup(
                f"[bold blue]MERCADOS  [{ec}]{exp['current']}/{exp['max']} expo[/{ec}][/bold blue]"
            ),
            border_style="blue",
        )

        # ── Eventos ──────────────────────────────────────────────────────────
        et = Table(show_header=False, box=None, padding=(0, 1), expand=True)
        et.add_column("time", style="dim white", no_wrap=True, width=10)
        et.add_column("msg",  no_wrap=False)

        if not events:
            et.add_row("", Text("Sin eventos aún…", style="dim"))
        else:
            for evt_ts, msg, kind in reversed(events):
                icon  = _KIND_ICON.get(kind, "·")
                style = _KIND_STYLE.get(kind, "white")
                et.add_row(evt_ts, Text(f"{icon}  {msg}", style=style))

        events_panel = Panel(et, title="[bold white]EVENTOS RECIENTES[/bold white]",
                             border_style="white")

        # ── Composición ───────────────────────────────────────────────────────
        mid = Table.grid(expand=True, padding=0)
        mid.add_column(min_width=22, max_width=28)
        mid.add_column(ratio=1)
        mid.add_row(wallet_panel, markets_panel)

        outer = Table.grid(expand=True, padding=0)
        outer.add_column()
        outer.add_row(header_panel)
        outer.add_row(mid)
        outer.add_row(events_panel)
        return outer


# ─── Null context manager ─────────────────────────────────────────────────────

class _NullCtx:
    def __enter__(self): return self
    def __exit__(self, *_): pass


# ─── Instancia nula si rich no disponible ────────────────────────────────────

class _NullDashboard:
    def live_context(self): return _NullCtx()
    def refresh(self): pass
    def set_status(self, *a, **kw): pass
    def update_cycle(self, *a, **kw): pass
    def update_wallet(self, *a, **kw): pass
    def update_market(self, *a, **kw): pass
    def remove_market(self, *a, **kw): pass
    def update_stats(self, *a, **kw): pass
    def update_exposure(self, *a, **kw): pass
    def push_event(self, *a, **kw): pass


def make_dashboard(bot_name: str, subtitle: str = "", max_markets: int = 3) -> BotDashboard:
    if RICH_OK:
        return BotDashboard(bot_name=bot_name, subtitle=subtitle, max_markets=max_markets)
    return _NullDashboard()  # type: ignore[return-value]

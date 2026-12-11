"""Command line and thin curses frontend."""
from __future__ import annotations

import argparse
import os
import sys
import tomllib
from contextlib import nullcontext
from pathlib import Path

from . import __version__
from .config import Config, load, user_config
from .demo import CHATS, Demo
from .monitor import Live
from .mqtt import BROKERS, delivery
from .tables import TABS, WINDOWS
from .view import View, guide

VIEWS = [name.lower() for name in TABS]


def palette(curses, color):
    styles = {"title": curses.A_REVERSE | curses.A_BOLD, "head": curses.A_REVERSE,
              "select": curses.A_REVERSE, "nav": curses.A_BOLD, "warn": curses.A_BOLD}
    if not color or not curses.has_colors():
        return styles
    try:
        curses.start_color()
        curses.use_default_colors()
        for i, (name, fg, bg) in enumerate((
            ("title", curses.COLOR_BLACK, curses.COLOR_CYAN),
            ("nav", curses.COLOR_CYAN, -1),
            ("select", curses.COLOR_BLACK, curses.COLOR_GREEN),
            ("head", curses.COLOR_WHITE, curses.COLOR_BLUE),
            ("muted", curses.COLOR_GREEN, -1),
            ("warn", curses.COLOR_YELLOW, -1),
        ), 1):
            curses.init_pair(i, fg, bg)
            styles[name] = curses.color_pair(i)
            if name in ("title", "nav", "warn"):
                styles[name] |= curses.A_BOLD
    except curses.error:
        pass
    return styles


def screen(win, source, view, color):
    import curses

    styles = palette(curses, color)
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    curses.set_escdelay(35)
    win.timeout(500)
    while True:
        height, width = win.getmaxyx()
        snapshot = source.sample()
        lines = view.frame(snapshot, width, height)
        win.erase()
        for y, (style, line) in enumerate(lines):
            try:
                win.addstr(y, 0, line, styles.get(style, 0))
            except curses.error:
                # Resize races and writing the bottom-right cell on ncurses.
                pass
        win.refresh()
        try:
            key = win.get_wch()
        except curses.error:
            continue
        if isinstance(key, int):
            key = curses.keyname(key).decode("ascii", "replace")
        if not view.key(key, snapshot, height):
            return 0


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="meshtop", description="MeshTop — read-only monitor for MeshCore repeaters",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=("Try the channel and sender views offline\n"
                "  meshtop --demo --view reach\n"
                "  meshtop --demo --view senders\n\n"
                "Live mode uses ~/.config/meshtop/config.toml when present.\n"
                "Press ? for keys, h for the guide or q to quit."),
    )
    p.add_argument("--version", action="version", version="%(prog)s " + __version__)
    inputs = p.add_mutually_exclusive_group()
    inputs.add_argument("--demo", action="store_true", help="simulate a station offline")
    inputs.add_argument("--config", type=Path, help="path to TOML configuration")
    p.add_argument("--view", choices=VIEWS, default="top", help="starting screen")
    p.add_argument("--window", type=int, choices=WINDOWS, default=60, help="packet history in seconds")
    p.add_argument("--no-color", action="store_true", help="use monochrome curses")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--guide", action="store_true", help="print the offline operator guide")
    mode.add_argument("--snapshot", action="store_true", help="print one screen to stdout, then exit")
    mode.add_argument("--check", action="store_true", help="check enabled readers; no message text")
    args = p.parse_args(argv)
    if args.guide:
        print(guide(), end="")
        return 0
    try:
        cfg = Config(station="Demo station") if args.demo else load(args.config or user_config())
    except (tomllib.TOMLDecodeError, UnicodeError, RuntimeError, OSError) as exc:
        p.error(f"cannot load config ({type(exc).__name__}). Check TOML and config.example.toml")
    except ValueError as exc:
        p.error(str(exc))
    if not args.snapshot and not args.check:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            p.error("interactive mode requires a terminal. Try --snapshot or --check")
        try:
            import curses
        except ImportError:
            p.error("interactive mode needs Python with curses support")
    channels = tuple(dict.fromkeys(c[0] for c in CHATS)) if args.demo else cfg.channels
    view = View(cfg.station, args.demo, channels, VIEWS.index(args.view), args.window)
    manager = nullcontext(Demo()) if args.demo else Live(cfg)
    with manager as source:
        if args.snapshot or args.check:
            data = source.sample(wait=True)
            if args.check:
                print(f"{cfg.station} / {'DEMO' if args.demo else 'LIVE'}")
                for name in ("stats", "archive", "channels", "host"):
                    status = data.health.get(name)
                    print(f"{name:10} {status.label(name, data.now) if status else 'off'}")
                for broker in BROKERS:
                    if broker.source in data.health:
                        state = data.health[broker.source].label(broker.source, data.now)
                        print(f"{broker.name:10} {state}   delivery {delivery(data, broker)}")
                    name = "reach_" + broker.source
                    if name in data.health:
                        print(f"{name:16} {data.health[name].label(name, data.now)}")
                if data.gui_rx_at:
                    print(f"GUI RX log age {max(0, int(data.now-data.gui_rx_at))}s"
                          + ("   CHECK GUI: radio active, RX log idle" if data.gui_lag else ""))
                print(f"RX source {data.source}   packets {len(data.packets)}   "
                      f"nodes {len(data.nodes)}   saved messages {len(data.messages)}")
                return int(not data.health or data.gui_lag or any(s.issue for s in data.health.values()))
            for _, line in view.frame(data, 110, 32):
                print(line.rstrip())
            return 0
        try:
            return curses.wrapper(screen, source, view, not args.no_color and "NO_COLOR" not in os.environ)
        except curses.error:
            p.error("cannot initialize terminal. Check TERM or use --snapshot")


def entrypoint():
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None

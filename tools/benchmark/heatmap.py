#!/usr/bin/env python3
"""Heatmaps of where an agent moved on the grid, from traced benchmark runs.

Run the benchmark with ``--trace`` so each level result carries one entry per
executed step, including the cells it touched (see trace_cells.py). This tool
counts those cells per level and draws them over the level's starting board.

    python tools/benchmark/bench.py --trace ... --run-dir results/run/my_run
    python tools/benchmark/heatmap.py results/run/my_run --gold --out tmp/heat

What is counted, per step (``--count``, comma separated):
  * focus: the agent's cell after the step, the avatar or, in games without
    one, the selected piece
  * targets: every cell the action named, e.g. a click or placement
  * changed: every cell whose board contents the step changed
The default is ``focus,targets``. A level where those give nothing (a game
with no avatar, selection or cell parameters) falls back to ``changed``.
Rejected steps are skipped unless ``--include-rejected`` is given.

One PNG is written per (model, level). With ``--gold`` the same level's gold
path is replayed through the engine and drawn alongside on the same colour
scale, so the agent's wandering can be read against the reference route. A
text grid of the counts is printed as well.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

_SCRIPT_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPT_DIR.parent.parent
for _p in (_REPO_ROOT, _SCRIPT_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from engines.python.gold_path import gold_path_actions  # noqa: E402
from engines.python.loader import load_pack  # noqa: E402
from engines.python._turn_engine import TurnEngine  # noqa: E402
from trace_cells import board_snapshot, focus_cell, step_cells  # noqa: E402

PACKS_DIR = _REPO_ROOT / "packs"
COUNTED_RESULTS = {"accepted", "won", "lost"}

Grid = list[list[int]]


# ── Reading results ──────────────────────────────────────────────────────────

def iter_results(paths: Iterable[Path]) -> Iterable[dict]:
    """Level results (``"type": "level"``) from .jsonl files or run dirs."""
    for path in paths:
        files = sorted(path.rglob("*.jsonl")) if path.is_dir() else [path]
        for file in files:
            with open(file) as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(rec, dict) and rec.get("type") == "level":
                        yield rec


COUNT_KINDS = ("focus", "targets", "changed")


def count_steps(steps: Iterable[dict], width: int, height: int, *,
                count: Iterable[str] = ("focus", "targets"),
                include_rejected: bool = False) -> Grid:
    """Per-cell counts of the traced steps for the given count kinds."""
    count = set(count)
    grid = [[0] * width for _ in range(height)]

    def bump(cell: Any) -> None:
        if (isinstance(cell, (list, tuple)) and len(cell) == 2
                and 0 <= cell[0] < width and 0 <= cell[1] < height):
            grid[cell[1]][cell[0]] += 1

    for step in steps:
        if "step" not in step:
            continue                      # reset / end marks
        result = step.get("result")
        if result not in COUNTED_RESULTS and not (include_rejected and result == "rejected"):
            continue
        cells = step.get("cells") or {}
        if "focus" in count:
            bump(cells.get("avatar") or cells.get("selected"))
        if "targets" in count:
            for target in cells.get("targets") or []:
                bump(target)
        if "changed" in count:
            for cell in cells.get("changed") or []:
                bump(cell)
    return grid


def is_empty(grid: Grid) -> bool:
    return not any(v for row in grid for v in row)


def parse_count(text: str) -> tuple[str, ...]:
    kinds = tuple(k.strip() for k in text.split(",") if k.strip())
    bad = [k for k in kinds if k not in COUNT_KINDS]
    if bad or not kinds:
        raise argparse.ArgumentTypeError(
            f"--count takes a comma list of {', '.join(COUNT_KINDS)}")
    return kinds


def gold_steps(game_def: Any, level_def: dict) -> list[dict]:
    """The gold path replayed through the engine, as trace-shaped steps."""
    engine = TurnEngine(game_def, level_def)
    steps = []
    for i, (action_id, params) in enumerate(gold_path_actions(level_def), 1):
        action = {"action": action_id, **params}
        before = board_snapshot(engine.state)
        result = engine.execute_turn(action_id, params)
        steps.append({
            "step": i,
            "result": "accepted" if result.accepted else "rejected",
            "cells": step_cells(game_def, engine.state, level_def, action, before),
        })
    return steps


# ── Drawing ──────────────────────────────────────────────────────────────────

def text_grid(grid: Grid) -> str:
    width = max((len(str(v)) for row in grid for v in row), default=1)
    head = " " * 4 + " ".join(f"{x:>{width}}" for x in range(len(grid[0]) if grid else 0))
    rows = [f"{y:>3} " + " ".join(f"{v:>{width}}" if v else f"{'.':>{width}}" for v in row)
            for y, row in enumerate(grid)]
    return "\n".join([head, *rows])


# Yellow (few) to dark red (most): readable over a faded board of any palette.
_HEAT_STOPS = ((255, 237, 160), (253, 141, 60), (189, 0, 38))


def heat_color(share: float) -> tuple[int, int, int]:
    share = min(1.0, max(0.0, share))
    pos = share * (len(_HEAT_STOPS) - 1)
    i = min(int(pos), len(_HEAT_STOPS) - 2)
    t = pos - i
    a, b = _HEAT_STOPS[i], _HEAT_STOPS[i + 1]
    return tuple(round(a[k] + (b[k] - a[k]) * t) for k in range(3))


def _wrap(draw, text: str, font, width: int) -> list[str]:
    lines, line = [], ""
    for part in text.split(" | "):
        candidate = f"{line} | {part}" if line else part
        if line and draw.textlength(candidate, font=font) > width:
            lines.append(line)
            line = part
        else:
            line = candidate
    return [*lines, line] if line else lines


def draw_panel(board_png: bytes, grid: Grid, scale: int, title: str):
    """Faded board with a heat layer, per-cell counts and a wrapped title."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageOps
    from board_image import CELL_PX, _cell_origin, _font

    board = Image.open(io.BytesIO(board_png)).convert("RGB")
    faded = ImageEnhance.Brightness(ImageOps.grayscale(board).convert("RGB")).enhance(1.0)
    faded = Image.blend(faded, Image.new("RGB", board.size, (255, 255, 255)), 0.55)
    panel = faded.convert("RGBA")
    heat = Image.new("RGBA", panel.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(heat)
    font = _font(max(12, CELL_PX // 3))
    for y, row in enumerate(grid):
        for x, value in enumerate(row):
            if not value:
                continue
            x0, y0 = _cell_origin(x, y)
            draw.rectangle([x0 + 1, y0 + 1, x0 + CELL_PX - 2, y0 + CELL_PX - 2],
                           fill=(*heat_color(value / scale if scale else 0), 225))
            label = str(value)
            box = draw.textbbox((0, 0), label, font=font)
            tx = x0 + (CELL_PX - (box[2] - box[0])) // 2
            ty = y0 + (CELL_PX - (box[3] - box[1])) // 2
            draw.text((tx, ty), label, font=font, fill=(255, 255, 255, 255),
                      stroke_width=2, stroke_fill=(0, 0, 0, 255))
    panel = Image.alpha_composite(panel, heat)

    title_font = _font(14)
    probe = ImageDraw.Draw(panel)
    lines = _wrap(probe, title, title_font, panel.width - 12)
    title_h = 8 + 18 * len(lines)
    out = Image.new("RGBA", (panel.width, panel.height + title_h), (250, 250, 250, 255))
    out.paste(panel, (0, title_h))
    out_draw = ImageDraw.Draw(out)
    for i, line in enumerate(lines):
        out_draw.text((6, 4 + 18 * i), line, font=title_font, fill=(30, 30, 30, 255))
    return out


def side_by_side(panels: list) -> bytes:
    from PIL import Image

    gap = 12
    w = sum(p.width for p in panels) + gap * (len(panels) - 1)
    h = max(p.height for p in panels)
    out = Image.new("RGBA", (w, h), (250, 250, 250, 255))
    x = 0
    for panel in panels:
        out.paste(panel, (x, h - panel.height))   # boards line up at the bottom
        x += panel.width + gap
    buf = io.BytesIO()
    out.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()


# ── Main ─────────────────────────────────────────────────────────────────────

def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_") or "run"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("results", nargs="+", type=Path,
                        help="bench .jsonl result files or run directories")
    parser.add_argument("--packs-dir", type=Path, default=PACKS_DIR)
    parser.add_argument("--level", action="append", default=[],
                        help="only these level ids (repeatable)")
    parser.add_argument("--model", default=None,
                        help="only results whose model_id contains this text")
    parser.add_argument("--attempt", type=int, default=None,
                        help="only steps of this attempt number")
    parser.add_argument("--count", type=parse_count, default=None,
                        help="comma list of focus, targets, changed "
                             "(default focus,targets; falls back to changed)")
    parser.add_argument("--include-rejected", action="store_true")
    parser.add_argument("--merge-models", action="store_true",
                        help="one heatmap per level across all models")
    parser.add_argument("--gold", action="store_true",
                        help="add the gold path's heatmap next to the agent's")
    parser.add_argument("--out", type=Path, default=None,
                        help="directory for PNGs (default: text grids only)")
    args = parser.parse_args(argv)

    groups: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    untraced = 0
    for rec in iter_results(args.results):
        if args.level and rec.get("level_id") not in args.level:
            continue
        if args.model and args.model not in str(rec.get("model_id", "")):
            continue
        if "trace" not in rec:
            untraced += 1
            continue
        model = "all models" if args.merge_models else str(rec.get("model_id", "?"))
        groups[(model, rec["pack_id"], rec["level_id"])].append(rec)

    if untraced:
        print(f"skipped {untraced} level result(s) without a trace (run bench.py with --trace)",
              file=sys.stderr)
    if not groups:
        print("no traced level results found", file=sys.stderr)
        return 1
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)

    packs: dict[str, tuple[Any, dict]] = {}
    for (model, pack_id, level_id), recs in sorted(groups.items()):
        if pack_id not in packs:
            packs[pack_id] = load_pack(args.packs_dir / pack_id)
        game_def, levels = packs[pack_id]
        level_def = levels[level_id]
        state = TurnEngine(game_def, level_def).state
        width, height = state.board.width, state.board.height

        steps = [s for rec in recs for s in rec["trace"]
                 if args.attempt is None or s.get("attempt") == args.attempt]
        count = args.count or ("focus", "targets")
        grid = count_steps(steps, width, height, count=count,
                           include_rejected=args.include_rejected)
        if args.count is None and is_empty(grid):
            count = ("changed",)
            grid = count_steps(steps, width, height, count=count,
                               include_rejected=args.include_rejected)
        wins = sum(1 for r in recs if r.get("success"))
        n_steps = sum(1 for s in steps if "step" in s)
        label = (f"{model} | {level_id} | runs {len(recs)} (won {wins}) | "
                 f"steps {n_steps} | {'+'.join(count)}")
        start = focus_cell(game_def, state, level_def)

        print(f"\n== {label}")
        if start is not None:
            print(f"start {start[0]} at {start[1]}")
        print(text_grid(grid))

        gold_grid = None
        if args.gold:
            gold = gold_steps(game_def, level_def)
            gold_grid = count_steps(gold, width, height, count=count)
            print(f"-- gold path ({len(gold)} steps)")
            print(text_grid(gold_grid))

        if args.out:
            from board_image import render_board_png
            board = render_board_png(game_def, state, args.packs_dir / pack_id, level_def)
            scale = max([v for row in grid for v in row]
                        + ([v for row in gold_grid for v in row] if gold_grid else []) + [1])
            panels = [draw_panel(board, grid, scale, label)]
            if gold_grid is not None:
                panels.append(draw_panel(board, gold_grid, scale,
                                         f"gold path | {level_id} | steps {len(gold)}"))
            name = f"{_slug(model)}__{_slug(level_id)}.png"
            (args.out / name).write_bytes(side_by_side(panels))
            print(f"wrote {args.out / name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

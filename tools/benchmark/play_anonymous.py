"""Play a level from the terminal with the anonymous benchmark observations."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import textwrap


SCRIPT_DIR = Path(__file__).resolve().parent
PACKS_DIR = SCRIPT_DIR.parents[1] / "packs"


def show_turn(prompt):
    observation, _, actions = prompt.partition("\nAVAILABLE ACTIONS:\n")
    action_line = actions.partition("\n")[0]
    labels = [entry["action"] for entry in json.loads(f"[{action_line}]")]
    goal = re.search(
        r"^GOAL: ([\s\S]*?)(?=\n(?:LAST ACTION:|PREVIOUS ATTEMPT:|CURRENT BOARD))",
        observation, re.MULTILINE,
    )
    if goal:
        print("\nGoal")
        print(textwrap.indent(goal[1].strip(), "  "))

    for label, heading in [
        ("Previous action", r"^LAST ACTION: (.*)$"),
        ("Previous board", r"^BOARD BEFORE:\n([\s\S]*?)(?=\n\n|\Z)"),
        ("Current board", r"^(?:CURRENT BOARD[^\n]*|BOARD AFTER[^\n]*):\n([\s\S]*?)(?=\n\n|\Z)"),
    ]:
        match = re.search(heading, observation, re.MULTILINE)
        if match:
            print(f"\n{label}")
            print(textwrap.indent(match[1], "  "))
    state = re.findall(
        r"^(?:Moves this attempt:|Inventory:|Selected:|Moves left:|Readout \d+:|The board did not change\.).*$",
        observation, re.MULTILINE,
    )
    if state:
        print()
        for line in dict.fromkeys(state):
            print("  " + line)
    print("\nAvailable actions")
    width = max(20, shutil.get_terminal_size().columns)
    print(textwrap.fill("  ".join(labels) or "None", width=width,
                        initial_indent="  ", subsequent_indent="  "))


def read_action(prompt):
    while True:
        choice = input("\nAction > ").strip()
        if choice in ("q", "quit"):
            return None
        if choice in ("d", "details"):
            print("\n" + prompt)
        elif choice == "give_up" or re.fullmatch(r"a[1-9]\d*", choice):
            return choice
        else:
            print("Enter an action label, d for details, give_up to restart, or q to quit.")


def play_level(packs_dir: Path, pack: str, level: str) -> int:
    command = [
        sys.executable, str(SCRIPT_DIR / "runner.py"),
        "--packs-dir", str(packs_dir),
        "--pack", pack, "--level", level, "--mode", "single", "--anon",
        "--attempt-multiplier", "2", "--total-multiplier", "3",
    ]
    print("Enter an action label. Use d for details, give_up to restart, or q to quit.")
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
    ) as runner:
        try:
            for line in runner.stdout:
                event = json.loads(line)
                match event["event"]:
                    case "state":
                        prompt = event["prompt"]
                        show_turn(prompt)
                        action = read_action(prompt)
                        if action is None:
                            break
                        runner.stdin.write(json.dumps({"action": action}) + "\n")
                        runner.stdin.flush()
                    case "reset":
                        print(f"\nStarting attempt {event['attempt']}")
                    case "won":
                        total = event["actions_total"]
                        unit = "action" if total == 1 else "actions"
                        print(f"\nSolved in {total} {unit}.")
                        return 0
                    case "lost":
                        print(f"\nRun ended ({event['loss_reason']}).")
                        return 0
            else:
                return runner.wait() or 1
        except (EOFError, KeyboardInterrupt):
            print()
        finally:
            runner.stdin.close()
    return 0


def discover_games(packs_dir: Path) -> list[tuple[str, str, list[str]]]:
    games = []
    root = packs_dir.resolve()
    for game_file in sorted(root.glob("*/game.json")):
        pack_dir = game_file.parent
        manifest_file = pack_dir / "manifest.json"
        if not all(path.resolve().is_relative_to(root) for path in (game_file, manifest_file)):
            continue
        if not manifest_file.is_file():
            continue
        try:
            game = json.loads(game_file.read_text(encoding="utf-8"))
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        levels = []
        for entry in game.get("levelSequence") or []:
            if entry.get("type") == "level" and entry.get("ref"):
                levels.append(entry["ref"])
        if levels:
            games.append((pack_dir.name, manifest.get("title") or pack_dir.name, levels))
    return games


def choose(options: list[str], prompt: str, *, default: int | None = None) -> int | None:
    for index, option in enumerate(options, start=1):
        print(f"  {index:2}. {option}")
    while True:
        choice = input(prompt).strip().lower()
        if choice in ("q", "quit"):
            return None
        if not choice and default is not None:
            return default
        try:
            index = int(choice) - 1
        except ValueError:
            index = -1
        if 0 <= index < len(options):
            return index
        print(f"Enter a number from 1 to {len(options)}, or q.")


def play_menu(packs_dir: Path) -> int:
    games = discover_games(packs_dir)
    if not games:
        print(f"No games with levels found in {packs_dir}.", file=sys.stderr)
        return 1
    game_names = [title for _, title, _ in games]
    while True:
        print("\nAnonymous Playtest")
        selected = choose(game_names, "\nGame number (q to quit) > ")
        if selected is None:
            return 0
        pack, title, levels = games[selected]
        print(f"\n{title}")
        level = choose(levels, "\nLevel number (Enter for the first level, q to go back) > ", default=0)
        if level is not None:
            play_level(packs_dir, pack, levels[level])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", nargs="?", help="Game pack ID")
    parser.add_argument("level", nargs="?", help="Level ID")
    parser.add_argument("--packs-dir", type=Path, default=PACKS_DIR,
                        help="Directory containing game packs (default: repository packs)")
    args = parser.parse_args()
    if (args.pack is None) != (args.level is None):
        parser.error("Provide both a pack and a level, or omit both to open the menu.")
    if args.pack is not None:
        return play_level(args.packs_dir, args.pack, args.level)
    try:
        return play_menu(args.packs_dir)
    except (EOFError, KeyboardInterrupt):
        print()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

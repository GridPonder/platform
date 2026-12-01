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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", help="Game pack ID")
    parser.add_argument("level", help="Level ID")
    parser.add_argument("--packs-dir", type=Path, default=PACKS_DIR,
                        help="Directory containing game packs (default: repository packs)")
    args = parser.parse_args()

    command = [
        sys.executable, str(SCRIPT_DIR / "runner.py"),
        "--packs-dir", str(args.packs_dir),
        "--pack", args.pack, "--level", args.level, "--mode", "single", "--anon",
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


if __name__ == "__main__":
    raise SystemExit(main())

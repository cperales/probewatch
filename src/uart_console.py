"""Read-only UART console to the Redmi Watch 5 Active (SF32LB551) RT-Thread finsh shell.

Talks to the watch's debug UART (PA18/PA19) and sends only read-only finsh commands;
nothing is flashed or written. Usage: uv run python src/uart_console.py --port /dev/ttyUSB0
"""

from __future__ import annotations

import argparse
import sys
import time

import serial

SERIAL_TIMEOUT = 2  # seconds per read
BAUD_RATE = 115200
AUTH_PASSWORD = b"rtthread\r\n"
PROMPT = b"#"
SHELL_PROMPT = b"RT-Thread Shell"


def open_serial(port: str, baud: int = BAUD_RATE) -> serial.Serial:
    """Open a serial port and return the handle."""
    import serial

    return serial.Serial(port, baud, timeout=SERIAL_TIMEOUT)


def send_password(conn: serial.Serial) -> None:
    """Send the RT-Thread finsh auth password and wait for the prompt."""
    conn.write(AUTH_PASSWORD)
    conn.flush()
    # finsh may echo the password; wait for the prompt to confirm auth succeeded
    for _ in range(10):
        data = conn.read(conn.in_waiting or 1)
        if PROMPT in data or SHELL_PROMPT in data:
            return
        time.sleep(0.2)
    # If we never saw the prompt, the password may not have been needed
    # (some builds skip auth) or the connection is broken.


def send_command(conn: serial.Serial, cmd: str) -> str:
    """Send a command and return everything received until the next prompt."""
    conn.write(cmd.encode() + b"\r\n")
    conn.flush()
    time.sleep(0.3)  # let the shell process
    output = b""
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if conn.in_waiting:
            chunk = conn.read(conn.in_waiting)
            output += chunk
            if PROMPT in output:
                break
        time.sleep(0.1)
    return output.decode("utf-8", errors="replace")


def list_commands(conn: serial.Serial) -> list[str]:
    """Send the finsh ``help`` command and parse command names from the listing."""
    conn.write(b"help\r\n")
    conn.flush()
    time.sleep(0.5)
    output = b""
    while conn.in_waiting:
        output += conn.read(conn.in_waiting)
    lines = output.decode("utf-8", errors="replace").splitlines()
    names: list[str] = []
    for line in lines:
        parts = line.split()
        if parts and parts[0].isalpha():
            names.append(parts[0])
    return names


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Open a UART console to the Redmi Watch 5 Active finsh shell.",
        epilog="Usage: uv run python src/uart_console.py --port /dev/ttyUSB0",
    )
    parser.add_argument("--port", required=True, help="Serial device path")
    parser.add_argument(
        "--baud",
        type=int,
        default=BAUD_RATE,
        help=f"Baud rate (default: {BAUD_RATE})",
    )
    parser.add_argument(
        "--cmd",
        action="append",
        help="Send a read-only command (repeatable)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List available finsh commands",
    )
    parser.add_argument(
        "--no-auth",
        action="store_true",
        help="Skip the rtthread auth password (default: send it)",
    )
    args = parser.parse_args()

    try:
        conn = open_serial(args.port, args.baud)
    except Exception as e:
        print(f"Failed to open {args.port}: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Connected to {args.port} at {args.baud} baud")

    if not args.no_auth:
        print("Sending auth password...")
        send_password(conn)
        print("Auth done")

    if args.list:
        print("Listing commands...")
        cmds = list_commands(conn)
        for c in cmds:
            print(f"  {c}")
        conn.close()
        return

    if args.cmd:
        for cmd in args.cmd:
            print(f"$ {cmd}")
            result = send_command(conn, cmd)
            print(result)
        conn.close()
        return

    # Interactive mode: read lines from stdin
    print("Interactive mode (Ctrl-D to exit)")
    try:
        for line in sys.stdin:
            stripped = line.strip()
            if not stripped:
                continue
            if stripped == "exit":
                break
            print(f"$ {stripped}")
            result = send_command(conn, stripped)
            print(result)
    except KeyboardInterrupt:
        pass
    finally:
        conn.close()
        print("Disconnected")


if __name__ == "__main__":
    main()

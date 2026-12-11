"""Operator commands for the web app login. Run them INSIDE the VM, where the service keeps its credentials:

    ./vm.sh ssh -t 'cd /mnt/orchestrator && python3 auth_cli.py show-token'      # token for scripts / MCP
    ./vm.sh ssh -t 'cd /mnt/orchestrator && python3 auth_cli.py reset-password'  # forgot the password (#62)
    ./vm.sh ssh -t 'cd /mnt/orchestrator && python3 auth_cli.py rotate-token'    # the token leaked: make a new one

Run on the host, they read the host's own ~/.config/goober, which the VM's service never uses.
The bearer token is never emitted by application startup or to non-interactive output.
"""
import argparse
import os
import sys
from pathlib import Path

from auth_core import format_bearer_token, load_or_create_secret
from auth_http import password_path


def credential_path():
    configured = os.environ.get("GOOBER_AUTH_FILE", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".config" / "goober" / "auth.json"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Manage the local Goober Swarm service credential.")
    parser.add_argument("command", choices=("show-token", "reset-password", "rotate-token"))
    args = parser.parse_args(argv)
    if args.command == "show-token":
        if not sys.stdout.isatty():
            parser.error("show-token requires an interactive terminal; refusing to print a credential to a pipe or log")
        secret = load_or_create_secret(credential_path())
        print("Goober Swarm bearer token (store securely; shown only on this explicit command):")
        print(format_bearer_token(secret))
        return 0
    if args.command == "rotate-token":
        # A new secret: the old bearer token stops working, and so does every browser session (they are signed with
        # it), so everyone signs in again with the same password. The new token is not printed: show-token shows it.
        path = credential_path()
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        load_or_create_secret(path)
        print("Token rotated: the old token and every browser session no longer work. Sign in again with your password;"
              " run show-token for the new token.")
        return 0
    if args.command == "reset-password":
        # Removing the password reopens first-visit setup, from the host computer only. Setting the new password starts
        # a new session generation, which ends every session from before.
        path = password_path()
        try:
            path.unlink()
        except FileNotFoundError:
            print("No password is set: open the swarm on the computer it runs on to choose one.")
            return 0
        print("Password removed. Open http://127.0.0.1:5700 on the computer the swarm runs on to choose a new one.")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

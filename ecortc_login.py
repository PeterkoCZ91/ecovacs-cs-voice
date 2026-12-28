#!/usr/bin/env python3
"""Sign in to your own Ecovacs account, save the token and list your robots.

    python ecortc_login.py --country CZ            # asks for e-mail and password
    python ecortc_login.py --country CZ --refresh  # renew the token, no password

The password is only used to sign in and is never stored. Two files are written
with mode 600: the token used by the other scripts and `account.json`, which
allows --refresh. Both are secrets: never commit or share them.

Needs the optional dependency in requirements-login.txt (Python 3.14+).
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import getpass
import hashlib
import inspect
import json
import os
import secrets
import sys
from typing import Any

DEFAULT_TOKEN_FILE = os.environ.get("ECOROBOT_TOKEN_FILE", "token.txt")
DEFAULT_ACCOUNT_FILE = "account.json"


def save_secret(path: str, text: str) -> None:
    """Write `text` to `path`, readable by the owner only."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        os.fchmod(fh.fileno(), 0o600)  # also tighten a file that already existed
        fh.write(text)


def load_account(path: str) -> dict[str, str]:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {}


def token_is_usable(token: str) -> bool:
    """The other scripts read the `u` and `r` claims from the token (a JWT)."""
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return bool(claims["u"] and claims["r"])
    except (IndexError, KeyError, TypeError, ValueError):
        return False


def robot_line(api: dict[str, Any]) -> str:
    """Arguments for one robot, ready to paste after a script name."""
    name = api.get("nick") or api.get("deviceName") or "robot"
    return f"{name}:  --eid {api.get('did')} --er {api.get('resource')} --et {api.get('class')}"


def device_verification_hint(*, has_login2: bool) -> str:
    """Explain the known sendEmailVerifyCode 0003 failure on older deebot-client builds."""
    if has_login2:
        return ""
    return (
        "Note: your installed deebot-client does not support the current app sign-in flow "
        "(use_login2). If sendEmailVerifyCode fails with code 0003, see "
        "https://github.com/DeebotUniverse/client.py/issues/2053 and PR #2114."
    )


async def run(args: argparse.Namespace) -> int:
    try:
        import aiohttp
        from deebot_client.api_client import ApiClient
        from deebot_client.authentication import Authenticator, create_rest_config
        from deebot_client.exceptions import DeebotError, DeviceVerificationRequiredError
        from deebot_client.models import AccountCredentials
    except ImportError:
        print("Missing dependency: pip install -r requirements-login.txt", file=sys.stderr)
        return 2

    saved = load_account(args.account_file)
    device_id = saved.get("device_id") or secrets.token_hex(16)
    account = None
    email, password_hash, password = "", "", ""
    if args.refresh:
        if not saved.get("access_token"):
            print(f"Nothing to refresh, run without --refresh first ({args.account_file}).", file=sys.stderr)
            return 2
        account = AccountCredentials(access_token=saved["access_token"], user_id=saved["user_id"])
    else:
        email = input("Ecovacs e-mail: ").strip()
        password = getpass.getpass("Password: ")
        password_hash = hashlib.md5(password.encode("utf-8")).hexdigest()  # noqa: S324

    async with aiohttp.ClientSession() as session:
        config = create_rest_config(session, device_id=device_id, alpha_2_country=args.country.upper())
        extra = {}
        # newer library versions offer the app's current sign-in flow (upstream PR #2114)
        if password and "use_login2" in inspect.signature(Authenticator).parameters:
            extra = {"use_login2": True, "password": password}
        auth = Authenticator(config, email, password_hash, account_credentials=account, **extra)
        try:
            try:
                credentials = await auth.authenticate()
            except DeviceVerificationRequiredError:
                if args.refresh:
                    raise
                hint = device_verification_hint(has_login2=bool(extra))
                if hint:
                    print(hint, file=sys.stderr)
                await auth.request_device_verification_code()
                credentials = await auth.verify_device(input("Code sent to your e-mail: "))

            save_secret(args.token_file, credentials.token)
            current = auth.account_credentials
            if current is not None:
                save_secret(args.account_file, json.dumps({
                    "device_id": device_id,
                    "access_token": current.access_token,
                    "user_id": current.user_id,
                }))
            print(f"Token saved to {args.token_file}")
            if not token_is_usable(credentials.token):
                print("Warning: this token lacks the claims the other scripts need.", file=sys.stderr)

            devices = await ApiClient(auth).get_devices()
            robots = [d.api for d in devices.mqtt] + list(devices.not_supported)
            print("Your robots:" if robots else "No robots found on this account.")
            for api in robots:
                print("  " + robot_line(api))
        except (DeebotError, aiohttp.ClientError) as exc:
            # only the type and message: request URLs can contain tokens
            detail = str(exc) if isinstance(exc, DeebotError) else "network or server error"
            print(f"Sign-in failed: {type(exc).__name__}: {detail}", file=sys.stderr)
            if args.refresh:
                print("The token could not be renewed, run again without --refresh.", file=sys.stderr)
            return 1
        finally:
            await auth.teardown()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Get your Ecovacs token and robot IDs")
    parser.add_argument("--country", required=True, help="two-letter account country, e.g. CZ")
    parser.add_argument("--token-file", default=DEFAULT_TOKEN_FILE)
    parser.add_argument("--account-file", default=DEFAULT_ACCOUNT_FILE)
    parser.add_argument("--refresh", action="store_true", help="renew the token without a password")
    return asyncio.run(run(parser.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())

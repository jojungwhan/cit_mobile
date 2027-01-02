#!/usr/bin/env python3
"""Generate a fresh RFC 6238 TOTP secret & otpauth:// URI for Google Authenticator / Authy."""

from __future__ import annotations

import argparse
from app.totp import build_otpauth_uri, generate_totp_secret


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a TOTP 2FA secret for an operator alias")
    parser.add_argument("--operator", default="it-lead", help="Operator alias (e.g. it-lead, op-a)")
    parser.add_argument("--issuer", default="CIT Remote Phone", help="Authenticator app issuer label")
    args = parser.parse_args()

    secret = generate_totp_secret()
    uri = build_otpauth_uri(secret, account=args.operator, issuer=args.issuer)
    print(f"Operator Alias : {args.operator}")
    print(f"TOTP Secret    : {secret}")
    print(f"Env entry      : OPERATOR_TOTP_SECRETS={args.operator}:{secret}")
    print(f"otpauth URI    : {uri}")
    print("")
    print("In Google Authenticator / Authy -> '+' -> 'Enter a setup key' -> paste the TOTP Secret (Time-based, 6 digits).")


if __name__ == "__main__":
    main()

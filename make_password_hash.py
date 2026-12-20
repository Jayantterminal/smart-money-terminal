"""Prints a hashed password for the APP_PASSWORD_HASH secret (so the real password is never stored).
Usage:  python make_password_hash.py        (asks for the password, nothing is echoed)"""
import getpass

import ui_utils as U

pw = getpass.getpass("New app password: ")
if pw != getpass.getpass("Repeat: "):
    raise SystemExit("Passwords differ.")
print("\nAdd this to Streamlit secrets (and remove APP_PASSWORD):\n")
print(f'APP_PASSWORD_HASH = "{U.make_password_hash(pw)}"')

"""Commands for the server itself: python manage.py migrate | first-admin | reset-password NAME"""
import getpass
import re
import sys

import auth
import store

NAME = re.compile(r"[a-z0-9][a-z0-9._-]{1,49}")


def ask_password(name):
    while True:
        first = getpass.getpass("Password: ")
        problem = auth.password_problem(first, name)
        if problem:
            print(problem)
        elif first != getpass.getpass("Again:    "):
            print("They differ. Try again.")
        else:
            return first


def first_admin():
    if any(u["user_role"] == "admin" and u["is_enabled"] for u in store.users()):
        print("There is an Admin already. Add more people in the portal.")
        return
    print("Create the first Admin of the portal.")
    while True:
        name = input("User name: ").strip().lower()
        if NAME.fullmatch(name):
            break
        print("Use 2 to 50 letters, digits, dots, - or _.")
    display = input("Full name: ").strip()[:200] or name
    store.add_user(name, display, "admin", auth.hash_password(ask_password(name)), False,
                   auth.entry(name, "create_user", detail="first Admin, created on the server"))
    print(f"Created. Sign in as {name}.")


def reset_password(name):
    user = next((u for u in store.users() if u["user_name"] == name.lower()), None)
    if not user:
        sys.exit(f"No user called {name}.")
    store.change_user(user["user_id"], {"password_hash": auth.hash_password(ask_password(name)),
                                        "must_change_password": False, "is_enabled": True},
                      auth.entry(user["user_name"], "reset_password", detail="on the server"))
    print("Changed. Restart the portal to use it.")


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["migrate"]:
            store.migrate()
        case ["first-admin"]:
            first_admin()
        case ["reset-password", name]:
            reset_password(name)
        case _:
            sys.exit(__doc__)

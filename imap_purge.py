#!/usr/bin/env python3
"""Delete all (or old) messages from an IMAP account to get back under quota.

Credentials come from the 1Password item `mail.webspace.bz` (via the `op` CLI):
username and password from the login fields, server from a field labelled
host/server/imap if present, otherwise the item title. --host/--user override.

Dry run by default: shows quota and per-folder message counts.
Nothing is deleted unless you pass --delete.

Examples:
  ~/.config/imap_purge.py                          # look first
  ~/.config/imap_purge.py --delete                 # delete everything
  ~/.config/imap_purge.py --older-than 365 --exclude Sent --delete
"""
import argparse
import datetime as dt
import imaplib
import json
import re
import subprocess
import sys

DEFAULT_ITEM = "mail.webspace.bz"
LIST_RE = re.compile(rb'\((?P<flags>[^)]*)\) (?P<delim>"[^"]*"|NIL) (?P<name>.+)')
BATCH = 500


def op_credentials(item):
    """Return (host, user, password) from a 1Password login item."""
    try:
        out = subprocess.run(
            ["op", "item", "get", item, "--format", "json", "--reveal"],
            check=True, capture_output=True, text=True,
        ).stdout
    except FileNotFoundError:
        sys.exit("1Password CLI `op` not found.")
    except subprocess.CalledProcessError as e:
        sys.exit(f"op item get {item!r} failed: {e.stderr.strip()}")
    data = json.loads(out)
    fields = data.get("fields", [])

    def by_purpose(p):
        return next((f.get("value") for f in fields if f.get("purpose") == p), None)

    def by_label(*names):
        return next((f.get("value") for f in fields
                     if f.get("label", "").lower() in names and f.get("value")), None)

    host = by_label("host", "server", "imap", "imap server", "imap host") or data.get("title")
    return host, by_purpose("USERNAME"), by_purpose("PASSWORD")


def quote(name: str) -> str:
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def list_folders(imap):
    typ, data = imap.list()
    if typ != "OK":
        sys.exit(f"LIST failed: {data}")
    folders = []
    for line in data:
        if not line:
            continue
        if isinstance(line, tuple):  # folder name sent as literal
            head, lit = line
            m = LIST_RE.match(head + b" x")
            flags, name = (m.group("flags") if m else b""), lit
        else:
            m = LIST_RE.match(line)
            if not m:
                continue
            flags, name = m.group("flags"), m.group("name")
        if b"\\noselect" in flags.lower():
            continue
        name = name.decode()
        if name.startswith('"') and name.endswith('"'):
            name = name[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        folders.append(name)
    return folders


def show_quota(imap):
    if "QUOTA" not in imap.capabilities:
        print("Server does not report quota (no QUOTA capability).")
        return
    try:
        typ, data = imap.getquotaroot("INBOX")
        for item in data:
            for line in item if isinstance(item, list) else [item]:
                if line and b"STORAGE" in line.upper():
                    print("Quota:", line.decode(errors="replace"))
    except imaplib.IMAP4.error as e:
        print("Quota query failed:", e)


def search_uids(imap, older_than):
    criteria = "ALL"
    if older_than:
        cutoff = dt.date.today() - dt.timedelta(days=older_than)
        criteria = f"BEFORE {cutoff.strftime('%d-%b-%Y')}"
    typ, data = imap.uid("SEARCH", None, criteria)
    if typ != "OK":
        raise imaplib.IMAP4.error(f"SEARCH failed: {data}")
    return data[0].split() if data and data[0] else []


def purge_folder(imap, uids):
    for i in range(0, len(uids), BATCH):
        chunk = b",".join(uids[i : i + BATCH]).decode()
        typ, data = imap.uid("STORE", chunk, "+FLAGS.SILENT", r"(\Deleted)")
        if typ != "OK":
            raise imaplib.IMAP4.error(f"STORE failed: {data}")
        print(f"  flagged {min(i + BATCH, len(uids))}/{len(uids)}", end="\r")
    print()
    imap.expunge()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--item", default=DEFAULT_ITEM, help=f"1Password item (default: {DEFAULT_ITEM})")
    p.add_argument("--host", help="override server from 1Password")
    p.add_argument("--user", help="override username from 1Password")
    p.add_argument("--port", type=int, default=993)
    p.add_argument("--starttls", action="store_true", help="plain IMAP on --port with STARTTLS instead of IMAPS")
    p.add_argument("--folder", action="append", help="only these folders (repeatable); default: all")
    p.add_argument("--exclude", action="append", default=[], help="skip folders containing this text (repeatable)")
    p.add_argument("--older-than", type=int, metavar="DAYS", help="only messages older than DAYS")
    p.add_argument("--delete", action="store_true", help="actually delete (otherwise dry run)")
    p.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    a = p.parse_args()

    host, user, password = op_credentials(a.item)
    host, user = a.host or host, a.user or user
    if not (host and user and password):
        sys.exit(f"Missing host/user/password in 1Password item {a.item!r}.")
    print(f"Account: {user} @ {host}:{a.port}")

    if a.starttls:
        imap = imaplib.IMAP4(host, a.port)
        imap.starttls()
    else:
        imap = imaplib.IMAP4_SSL(host, a.port)
    imap.login(user, password)

    show_quota(imap)
    folders = a.folder or list_folders(imap)
    folders = [f for f in folders if not any(x.lower() in f.lower() for x in a.exclude)]

    plan = []
    for f in folders:
        typ, _ = imap.select(quote(f), readonly=True)
        if typ != "OK":
            print(f"  skip (cannot select): {f}")
            continue
        uids = search_uids(imap, a.older_than)
        print(f"{len(uids):>8}  {f}")
        if uids:
            plan.append((f, len(uids)))
        imap.close()

    total = sum(n for _, n in plan)
    print(f"{total:>8}  TOTAL" + (f" (older than {a.older_than} days)" if a.older_than else ""))

    if not a.delete:
        print("\nDry run - nothing deleted. Add --delete to purge.")
        imap.logout()
        return
    if not total:
        imap.logout()
        return
    if not a.yes:
        ans = input(f"\nPermanently delete {total} messages in {len(plan)} folders on {host}? Type 'DELETE': ")
        if ans != "DELETE":
            sys.exit("Aborted.")

    for f, _ in plan:
        print(f"Purging {f} ...")
        imap.select(quote(f))
        uids = search_uids(imap, a.older_than)  # re-search in read-write mode
        if uids:
            purge_folder(imap, uids)
        imap.close()

    print()
    show_quota(imap)
    imap.logout()


if __name__ == "__main__":
    main()

"""Emails about alerts: one when an alert starts, and one when it is over."""
import base64
import datetime as dt
import email.message
import email.policy
import email.utils
import json
import logging
import os
import re
import smtplib
import socket
import ssl
import threading

import collector as c
import store

log = logging.getLogger("webadmin.mail")

PASSWORD = os.environ.get("WEBADMIN_MAIL_PASSWORD", "/etc/monetdb-webadmin/mail")     # written by scripts/mail_password.sh
TIMEOUT = 20
KEEP = dt.timedelta(days=1)                   # news that could not be sent for so long is dropped
MOST_WAITING = 500
MOST_LINES = 30                               # alerts in one email
LONGEST_WAIT = 60                             # minutes between tries when it keeps failing
ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*")
HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
OFF = {"on": False, "send": "all", "to": [], "host": "", "port": 587, "security": "starttls", "sender": "", "user": ""}


class MailError(Exception):
    pass


def password():
    """(mail server, password), or None. The password goes only to the mail server that it was set for."""
    try:
        with open(PASSWORD, encoding="utf-8") as f:
            host, secret, *_ = f.read().split("\n")
        return (host, secret) if host and secret else None
    except (OSError, ValueError):
        return None


def ready(message, settings, recipients):
    message["From"] = settings["sender"]
    message["To"] = ", ".join(recipients)
    message["Date"] = email.utils.formatdate(localtime=True)
    message["Message-ID"] = email.utils.make_msgid(domain=settings["sender"].rpartition("@")[2])
    message["Auto-Submitted"] = "auto-generated"
    return message


def send(settings, subject, text):
    host, secret = settings["host"], None
    if settings["user"]:
        found = password()
        if not found:
            raise MailError("The password is not set yet. Set it on the server, in the folder of the portal, with: sudo bash scripts/mail_password.sh")
        if found[0] != host.lower():
            raise MailError(f"The password on the server is for {found[0]}, not for {host}. Set it again in the folder of the portal, with: sudo bash scripts/mail_password.sh")
        secret = found[1]
    message = email.message.EmailMessage(policy=email.policy.default.clone(max_line_length=900))      # a short limit breaks the subject
    message["Subject"] = " ".join(subject.split())[:200]
    message.set_content(text)
    ready(message, settings, settings["to"])
    where = f"{host}, port {settings['port']}"
    context = ssl.create_default_context()
    try:
        plain = smtplib.SMTP if settings["security"] != "tls" else None
        with plain(host, settings["port"], timeout=TIMEOUT) if plain else smtplib.SMTP_SSL(host, settings["port"], timeout=TIMEOUT, context=context) as s:
            if settings["security"] == "starttls":
                s.starttls(context=context)
            if secret is not None:
                try:
                    sign_in(s, settings["user"], secret)
                except smtplib.SMTPServerDisconnected:           # some servers hang up after a wrong password
                    raise MailError(f"{host} closed the connection during the sign-in. Most likely the user name or password is wrong.") from None
            refused = s.send_message(message, settings["sender"], settings["to"])
    except ssl.SSLCertVerificationError as e:
        raise MailError(f"The certificate of {host} cannot be trusted: {e.verify_message}.") from None
    except ssl.SSLError:
        raise MailError(f"{where} does not work with this security. STARTTLS is mostly on port 587, and TLS on port 465.") from None
    except smtplib.SMTPNotSupportedError:
        raise MailError(f"{host} does not offer STARTTLS on this port. Choose TLS or another port." if settings["security"] == "starttls" and secret is None
                        else f"{host} does not offer this security, or no sign-in, on this port.") from None
    except smtplib.SMTPAuthenticationError as e:
        raise MailError(f"{host} refused the user name or password" + answer(e.smtp_code, e.smtp_error)) from None
    except smtplib.SMTPSenderRefused as e:
        raise MailError(f"{host} refused the address in From" + answer(e.smtp_code, e.smtp_error)) from None
    except smtplib.SMTPRecipientsRefused as e:
        raise MailError(f"{host} refused every address: {', '.join(e.recipients)}.") from None
    except smtplib.SMTPServerDisconnected:
        raise MailError(f"{where} closed the connection. Look at the port and the security.") from None
    except smtplib.SMTPResponseException as e:
        raise MailError(f"{host} did not take the email" + answer(e.smtp_code, e.smtp_error)) from None
    except socket.gaierror:
        raise MailError(f"There is no mail server with the name {host}, or this server cannot look up names.") from None
    except (OSError, smtplib.SMTPException) as e:
        log.info("sending failed: %s", e)
        raise MailError(f"{where} does not answer. Look at the name and port, and whether a firewall is in between.") from None
    return sorted(refused)


def sign_in(s, user, secret):
    if (user + secret).isascii():
        return s.login(user, secret)
    s.ehlo_or_helo_if_needed()                # smtplib itself fails on letters such as ö
    if "PLAIN" not in s.esmtp_features.get("auth", "").upper().split():
        raise smtplib.SMTPNotSupportedError("no AUTH PLAIN")
    code, text = s.docmd("AUTH", "PLAIN " + base64.b64encode(f"\0{user}\0{secret}".encode()).decode())
    if code != 235:
        raise smtplib.SMTPAuthenticationError(code, text)


def answer(code, text):
    text = " ".join((text.decode(errors="replace") if isinstance(text, bytes) else str(text)).split())[:200]
    return f": {code} {text}"


def clock(t):
    t = t.replace(tzinfo=dt.timezone.utc).astimezone()
    return f"{t.day} {t:%b} at {t:%H:%M} ({t.tzname()})"


def span(seconds):
    minutes = round(seconds / 60)
    if minutes < 1:
        return "less than a minute"
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    parts = [f"{n} {word}{'' if n == 1 else 's'}" for n, word in ((days, "day"), (hours, "hour"), (minutes, "minute")) if n]
    return " and ".join(parts[:2])


def words(alert):
    """The message, without the text of a query, because that can hold business data."""
    if alert["metric"] == "long_query_minutes":
        return alert["message"].split(" minutes: ", 1)[0] + " minutes. The text of the query is only in the portal."
    return alert["message"]


def compose(starts, overs, still_open, names, link):
    """(subject, text) of one email about everything new."""
    starts = sorted(starts, key=lambda x: (x["severity"] != "critical", x["raised_at"]))
    overs = sorted(overs, key=lambda x: x["raised_at"])

    def title(alert):
        return names.get(alert["metric"], "An alert") + (f", {alert['database']}" if alert["database"] else "")
    first, more = (starts or overs)[0], len(starts) + len(overs) - 1
    subject = f"{('Critical' if first['severity'] == 'critical' else 'Warning') if starts else 'Over'}: {title(first)} ({c.SERVER_NAME})" + (f", and {more} more" if more else "")
    lines = [f"{'CRITICAL' if x['severity'] == 'critical' else 'WARNING'}. {words(x)}\nSince {clock(x['raised_at'])}." for x in starts]
    lines += [f"OVER. {title(x)}\n{words(x)}\nIt started on {clock(x['raised_at'])} and lasted {span((x['cleared_at'] - x['raised_at']).total_seconds())}." for x in overs]
    if len(lines) > MOST_LINES:
        lines = lines[:MOST_LINES] + [f"And {len(lines) - MOST_LINES} more. They are all in the portal."]
    if still_open:
        lines.append(f"Also still open: {still_open}.")
    return subject, "\n\n".join([*lines, f"Open the portal: {link}"]) + "\n"


class AlertMail:
    """Runs beside the collector, so that a slow mail server never holds up the readings."""

    def __init__(self, alerts, link):
        self.alerts, self.link = alerts, link
        self.lock, self.sending = threading.Lock(), threading.Lock()
        self.settings, self.waiting = dict(OFF), []      # waiting: (when, "start" or "over", alert)
        self.last = None                      # how the last email went
        self.loaded, self.failed, self.next_try = False, 0, None

    def load(self):
        found = store.settings()
        with self.lock:
            self.settings = {**OFF, **json.loads(found.get("email", "{}"))}
            if not self.loaded:
                self.last, self.loaded = json.loads(found.get("last_email", "null")), True

    def save(self, settings, user, audit):
        store.save_setting("email", json.dumps(settings), user, audit)
        with self.lock:
            self.settings, self.failed, self.next_try = {**OFF, **settings}, 0, None
            if not settings["on"]:
                self.waiting.clear()

    def every_minute(self):
        try:
            self.load()
        except Exception as e:
            log.warning("cannot read the settings for email, using the last known: %s", e)
        news, now = self.alerts.take_news(), c.utcnow()
        with self.lock:
            if not self.settings["on"]:
                self.waiting.clear()
                return
            for kind, alert in news:
                if self.settings["send"] == "critical" and alert["severity"] != "critical":
                    continue
                if kind == "over":            # over before anyone was told: nobody needs to know
                    told = [w for w in self.waiting if w[1] == "start" and (w[2]["key"], w[2]["raised_at"]) == (alert["key"], alert["raised_at"])]
                    if told:
                        self.waiting.remove(told[0])
                        continue
                self.waiting.append((now, kind, alert))
            self.waiting = [w for w in self.waiting if now - w[0] < KEEP][-MOST_WAITING:]
            due = self.waiting and (self.next_try is None or now >= self.next_try)
        if due and self.sending.acquire(blocking=False):
            threading.Thread(target=self.send_waiting, name="email", daemon=True).start()

    def send_waiting(self):
        """The caller has taken self.sending."""
        try:
            with self.lock:
                batch, settings = list(self.waiting), self.settings
            if not batch:
                return
            starts, overs = [a for _, k, a in batch if k == "start"], [a for _, k, a in batch if k == "over"]
            new = {a["key"] for a in starts}
            others = sum(1 for a in self.alerts.now(keys=True) if a["key"] not in new and (settings["send"] == "all" or a["severity"] == "critical"))
            names = {metric: rule["name"] for metric, rule in self.alerts.rules.items()}
            try:
                refused = send(settings, *compose(starts, overs, others, names, self.link))
            except MailError as e:
                self.went(settings, str(e))
                with self.lock:
                    self.failed += 1
                    self.next_try = c.utcnow() + dt.timedelta(minutes=min(LONGEST_WAIT, 2 ** (self.failed - 1)), seconds=-10)
                log.warning("cannot send email: %s", e)
                return
            with self.lock:
                self.waiting = [w for w in self.waiting if not any(w is b for b in batch)]
                self.failed, self.next_try = 0, None
            self.went(settings, None, refused)
            log.info("sent an email about %d alerts to %d addresses", len(batch), len(settings["to"]) - len(refused))
        except Exception:
            log.exception("email")
            self.went(self.settings, "Something went wrong. The log of the portal says more.")
        finally:
            self.sending.release()

    def went(self, settings, error, refused=()):
        with self.lock:
            self.last = {"at": c.utcnow().isoformat(), "count": len(settings["to"]) - len(refused), "error": error, "refused": list(refused)}
            value = json.dumps(self.last)[:2000]
        try:
            store.save_setting("last_email", value if value.endswith("}") else "null", "portal")
        except Exception as e:                # only for the screen
            log.warning("cannot store how the last email went: %s", e)

    def test(self, settings):
        """With the settings on the screen, also before they are saved."""
        with self.sending:
            refused = send(settings, f"Test from MonetDB Web Admin ({c.SERVER_NAME})",
                           f"This is a test. The portal on {c.SERVER_NAME} can send emails about alerts to this address.\n\nOpen the portal: {self.link}\n")
        with self.lock:
            self.next_try = None              # it works now, so what waits can go at once
        return refused

    def problem(self):
        with self.lock:
            return self.last["error"] if self.settings["on"] and self.last and self.last.get("error") else None

    def show(self):
        found = password()
        with self.lock:
            return {**self.settings, "password_for": found and found[0], "waiting": len(self.waiting),
                    "last": self.last and {**self.last, "at": self.last["at"] + "Z"}}

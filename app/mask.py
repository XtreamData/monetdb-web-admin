"""Hides IP addresses and paths of files in everything the portal sends to a browser. Nothing is changed in what is stored."""
import ipaddress
import re

IP, PATH = "***.***.***.***", "/***"

_IP4 = re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?!\d|\.\d)")
_IP4_IN_6 = re.compile(r"(?<![\w:.])[0-9A-Fa-f:]*:(?=(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d))")        # ::ffff:10.0.0.1
_IP_NAME = re.compile(r"\bip-\d{1,3}(?:-\d{1,3}){3}\b", re.I)                           # ip-10-0-0-5.example.com
_IP6 = re.compile(r"(?<![\w:.])[0-9A-Fa-f:]*:[0-9A-Fa-f:]*(?![\w:])")
_ROOTS = "bin|boot|data|dev|etc|home|lib|lib64|media|mnt|opt|proc|root|run|sbin|srv|sys|tmp|usr|var|Users|Volumes"
_WORD = r"[\w.@%+~$-]"
_PATHS = [(re.compile(p), to) for p, to in (
    (r"""(['"])(?:~?/|\.{1,2}/)[\w.~$@%*-][^'"\n]*\1""", r"\1" + PATH + r"\1"),          # in quotes, also with spaces
    (r"""(['"])(?:[A-Za-z]:[\\/]|\\\\[\w.])[^'"\n]*\1""", r"\1" + PATH + r"\1"),        # the same on Windows
    (r"(?<=:)///?/?(?<=///)[^\s'\"<>;,()]+", "//" + PATH),                               # mapi:monetdb:///a/b, file:///a
    (rf"(?<![\w/:*.)\]~])(?:~|\.{{1,2}})?/(?:{_WORD}+/)+{_WORD}*", PATH),                # /a/b, ~/a/b, ../a/b
    (rf"(?<![\w/:*.)\]~])/(?:{_ROOTS})(?![\w-])(?:/|\.\w+)*", PATH),                               # /tmp
    (rf"(?<![\w/:*.)\]~])~/{_WORD}+", PATH),
    (r"(?<![A-Za-z])[A-Za-z]:\\[^\s'\"<>|]*", PATH),
    (r"(?<!\\)\\\\[\w.-]+\\[^\s'\"<>|]+", PATH))]


def _six(found):
    text = found[0]
    try:
        if text.strip(":") or text == "::" == found.string.strip():      # a::b is an address, but :: alone is SQL
            ipaddress.IPv6Address(text)
            return IP
    except ValueError:                        # a time, for example
        pass
    return text


def text(s):
    if re.match(r"~?/[\w.]", s) and "\n" not in s:       # nothing but a path
        return PATH
    if "/" in s or "\\" in s:
        for pattern, to in _PATHS:
            s = pattern.sub(lambda m, to=to: m.expand(to) if "\\1" in to else to, s)
    if ":" in s:
        s = _IP4_IN_6.sub(lambda m: "" if "::" in m[0] else m[0], s)
        s = _IP6.sub(_six, s)
    if "." in s:
        s = _IP4.sub(IP, s)
    return _IP_NAME.sub(IP, s) if "-" in s else s


def everything(x):
    if isinstance(x, str):
        return text(x)
    if isinstance(x, list):
        return [everything(v) for v in x]
    if isinstance(x, dict):
        return {k: everything(v) for k, v in x.items()}
    return x

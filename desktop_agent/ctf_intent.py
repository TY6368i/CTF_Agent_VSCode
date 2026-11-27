"""Recognize an explicitly supplied CTF target in a natural-language turn.

The address comes from the user's message. Challenge files and model output
cannot silently add a network target to the current task.
"""

import re

from .dreamhack_target import parse_target
from .ignite_agent import target_ip


_DREAMHACK_CUE = re.compile(r'dreamhack\.games', re.I)
_IPV4 = re.compile(r'(?<![\w.])10(?:\.\d{1,3}){3}(?![\w.])')
_CTF_CUE = re.compile(r'(?i)\b(?:ctf|tryhackme|thm|flag|pwn|reversing|reverse)\b|실습|문제|플래그')


def natural_ctf_target(message):
    """Return (kind, target, problem) for a user-stated target, or None.

    This is routing, not a claim that the target is reachable or vulnerable.
    """
    if not isinstance(message, str):
        return None
    problem = ' '.join(message.split())
    if not problem:
        return None
    if len(problem) > 4000:
        raise ValueError('CTF 목표는 4000자 이내로 입력하세요.')
    if _DREAMHACK_CUE.search(message):
        return 'dreamhack', parse_target(message), problem
    ips = set(_IPV4.findall(message))
    if ips and _CTF_CUE.search(message):
        if len(ips) != 1:
            raise ValueError('CTF 실습 대상 IP를 하나만 입력하세요.')
        return 'tryhackme', target_ip(ips.pop()), problem
    return None

"""Single shared rate limiter (slowapi)."""
from __future__ import annotations

from slowapi import Limiter

from .security import client_ip

limiter = Limiter(key_func=client_ip, headers_enabled=False, strategy="fixed-window")

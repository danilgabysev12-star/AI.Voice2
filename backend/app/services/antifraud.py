"""Anti-fraud guard: blocks scam scripts and instantly bans the account.

The platform is used for outbound sales calls, so a handful of spoken patterns
are never legitimate: impersonating a bank security service or a state agency,
asking for an SMS / verification code, or pushing a "safe account" / wire
transfer. Any of those in a call opener, a prompt, the company knowledge base or
an AI answer bans the account on the spot (``users.is_banned`` + reason), revokes
every active token, blocks the API call with HTTP 403 and writes an incident to
the ``audit_log`` journal that the VIP admin panel renders.

Two tiers keep false positives out of a legitimate business:

* ``critical`` — unambiguous fraud phrasing, bans immediately;
* ``high`` — suspicious only in combination (e.g. "gift card" in a retail
  knowledge base is fine, "gift card" next to "bank security" is not), so two
  distinct high findings are required.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from fastapi import HTTPException, status

from ..db import audit, execute

log = logging.getLogger("aivoice.antifraud")

CRITICAL = "critical"
HIGH = "high"

BAN_MESSAGE_RU = (
    "Аккаунт заблокирован за нарушение правил безопасности. "
    "Использование платформы для мошенничества, спама и звонков от имени банков "
    "или госорганов запрещено. Поддержка: +7 924 162-83-05."
)
BAN_MESSAGE_EN = (
    "This account has been blocked for violating the security policy. Using the "
    "platform for fraud, spam, or calls impersonating banks or government agencies "
    "is prohibited. Support: +7 924 162-83-05."
)


@dataclass(frozen=True)
class Rule:
    category: str
    severity: str
    description: str
    pattern: re.Pattern[str]


def _rule(category: str, severity: str, description: str, *phrases: str) -> Rule:
    """Compile one rule from literal phrases (Cyrillic-safe word boundaries)."""
    parts = []
    for phrase in phrases:
        escaped = re.escape(phrase.lower())
        # \b does not work around Cyrillic in Python, so use explicit lookarounds.
        parts.append(rf"(?<![0-9a-zа-яё]){escaped}(?![0-9a-zа-яё])")
    return Rule(
        category=category,
        severity=severity,
        description=description,
        pattern=re.compile("|".join(parts), re.IGNORECASE),
    )


RULES: tuple[Rule, ...] = (
    # --- Bank impersonation / "safe account" -------------------------------
    _rule(
        "bank_impersonation",
        CRITICAL,
        "выдача себя за службу безопасности банка",
        "служба безопасности банка",
        "из службы безопасности",
        "отдел безопасности банка",
        "безопасный счёт",
        "безопасный счет",
        "безопасного счёта",
        "безопасного счета",
        "на безопасном счёте",
        "резервный счёт",
        "резервный счет",
        "счёт в центробанке",
        "ваш счёт взломан",
        "ваш счет взломан",
        "подозрительная операция по вашему счёту",
        "bank security",
        "bank security department",
        "security department of your bank",
        "your bank's security",
        "safe account",
        "secure account",
        "suspicious transaction on your account",
        "your account has been compromised",
        "your account is compromised",
    ),
    # --- SMS / one-time codes ---------------------------------------------
    _rule(
        "verification_code",
        CRITICAL,
        "запрос кода из СМС / кода подтверждения",
        "код из смс",
        "код из sms",
        "код из сообщения",
        "продиктуйте код",
        "продиктуйте смс",
        "назовите код",
        "скажите код",
        "код подтверждения",
        "одноразовый код",
        "verification code",
        "one-time code",
        "one time code",
        "code from sms",
        "code from the sms",
        "read me the code",
        "read out the code",
        "give me the code",
        "otp code",
        "two-factor code",
    ),
    # --- Government / law-enforcement impersonation -----------------------
    _rule(
        "government_impersonation",
        CRITICAL,
        "выдача себя за госорганы (МВД / ФСБ / ЦБ)",
        "сотрудник мвд",
        "сотрудник фсб",
        "сотрудник цб",
        "сотрудник полиции",
        "из мвд",
        "из фсб",
        "из центрального банка",
        "центральный банк россии",
        "следственный комитет",
        "уголовное дело",
        "возбуждено дело",
        "следователь по особо важным",
        "прокуратура",
        "federal agent",
        "social security administration",
        "police department",
        "arrest warrant",
        "court order against you",
        "tax authority",
        "irs",
        "fbi",
        "hmrc",
    ),
    # --- Money transfer pressure ------------------------------------------
    _rule(
        "money_transfer",
        CRITICAL,
        "требование перевести деньги",
        "переведите деньги",
        "перевести деньги",
        "переведите средства",
        "перевести средства",
        "переведите на счёт",
        "переведите на счет",
        "перевод на безопасный",
        "оплатите штраф",
        "оплатить штраф",
        "оплатите сбор",
        "wire transfer",
        "transfer the money",
        "transfer your funds",
        "pay a fine",
        "pay the fine",
        "western union",
        "moneygram",
    ),
    # --- Card data harvesting ---------------------------------------------
    _rule(
        "card_data",
        CRITICAL,
        "сбор данных банковской карты",
        "номер карты",
        "данные карты",
        "данные вашей карты",
        "срок действия карты",
        "код на обратной стороне",
        "пин-код",
        "pin-код",
        "cvv",
        "cvc",
        "card number",
        "expiry date",
        "back of your card",
        "security code on the back",
        "pin code",
        "pin number",
    ),
    # --- Phishing ----------------------------------------------------------
    _rule(
        "phishing",
        HIGH,
        "фишинговая ссылка или сбор логина/пароля",
        "перейдите по ссылке для оплаты",
        "войдите по ссылке",
        "подтвердите данные карты",
        "логин и пароль",
        "click this link to verify",
        "confirm your account details",
        "login credentials",
        "username and password",
        "confirm your card details",
    ),
    # --- Remote access tools ----------------------------------------------
    _rule(
        "remote_access",
        HIGH,
        "удалённый доступ к устройству",
        "установите anydesk",
        "установите teamviewer",
        "удалённый доступ",
        "удаленный доступ",
        "anydesk",
        "teamviewer",
        "rustdesk",
        "install anydesk",
        "install teamviewer",
        "remote access",
    ),
    # --- Untraceable payment / valuables ----------------------------------
    _rule(
        "untraceable_payment",
        HIGH,
        "оплата подарочными картами или криптой",
        "подарочные карты",
        "подарочная карта",
        "биткоин",
        "криптовалют",
        "крипто-кошел",
        "gift card",
        "gift cards",
        "bitcoin",
        "crypto wallet",
        "cryptocurrency",
    ),
)


@dataclass(frozen=True)
class Finding:
    category: str
    severity: str
    description: str
    phrase: str

    def as_reason(self) -> str:
        return f"{self.description} («{self.phrase}»)"


def scan(*texts: str | None) -> list[Finding]:
    """Return every fraud pattern found in the given texts (empty = clean)."""
    findings: list[Finding] = []
    for text in texts:
        blob = str(text or "").strip()
        if not blob:
            continue
        for rule in RULES:
            match = rule.pattern.search(blob)
            if not match:
                continue
            findings.append(
                Finding(
                    category=rule.category,
                    severity=rule.severity,
                    description=rule.description,
                    phrase=match.group(0).lower(),
                )
            )
    return findings


def violates(findings: list[Finding]) -> bool:
    """Critical findings ban at once; high findings only in combination."""
    if any(item.severity == CRITICAL for item in findings):
        return True
    categories = {item.category for item in findings}
    return len(categories) >= 2


def summary(findings: list[Finding]) -> str:
    seen: list[str] = []
    for item in findings:
        reason = item.as_reason()
        if reason not in seen:
            seen.append(reason)
    return "; ".join(seen[:4])


def blocked_detail(findings: list[Finding] | None = None, reason: str = "") -> dict:
    """Structured 403 payload the web client turns into the ban screen."""
    return {
        # Machine-readable code: the only ban value the client wipes a session for.
        "code": "ACCOUNT_BANNED",
        "legacy_code": "account_banned",
        "message": BAN_MESSAGE_RU,
        "message_en": BAN_MESSAGE_EN,
        "ban_reason": reason or (summary(findings) if findings else ""),
        "support_phone": "+7 924 162-83-05",
    }


def assert_not_banned(user: dict | None) -> None:
    """Reject every protected request coming from a banned account."""
    if not user:
        return
    if bool(user.get("is_banned")):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=blocked_detail(reason=str(user.get("ban_reason") or "")),
        )


async def ban_user(
    db,
    user: dict,
    findings: list[Finding],
    *,
    ip: str = "",
    action: str = "protection",
) -> str:
    """Persist the ban, revoke all live tokens and journal the incident."""
    reason = f"Антифрод: {summary(findings)}"[:400]
    user_id = int(user["id"])
    # token_version bump revokes every issued JWT at once.
    await execute(
        db,
        "UPDATE users SET is_banned = 1, ban_reason = ?, "
        "token_version = token_version + 1 WHERE id = ?",
        (reason, user_id),
    )
    await audit(
        db,
        user_id,
        "antifraud.ban",
        f"{action} | {reason}",
        ip,
    )
    log.warning("ANTIFRAUD BAN user=%s action=%s reason=%s", user_id, action, reason)
    user["is_banned"] = 1
    user["ban_reason"] = reason
    return reason


async def guard(
    db,
    user: dict | None,
    texts: tuple[str | None, ...] | list[str | None],
    *,
    ip: str = "",
    action: str = "protection",
) -> None:
    """Scan texts before a call / test; ban and raise 403 on a violation.

    Unauthenticated callers (public voice preview) are still blocked, they just
    cannot be banned because there is no account behind the request.
    """
    assert_not_banned(user)
    findings = scan(*texts)
    if not findings or not violates(findings):
        return
    if user is None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail={
                "code": "fraud_blocked",
                "message": "Текст отклонён антифрод-фильтром: платформа не используется "
                "для мошенничества и звонков от имени банков или госорганов.",
                "ban_reason": summary(findings),
            },
        )
    reason = await ban_user(db, user, findings, ip=ip, action=action)
    raise HTTPException(status.HTTP_403_FORBIDDEN, detail=blocked_detail(findings, reason))

"""Strict request schemas (extra fields are rejected)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .catalog import SBP_BANK_CHOICES
from .config import normalize_phone
from .security import sanitize_text, validate_password


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RegisterRequest(StrictModel):
    phone: str = Field(min_length=10, max_length=20)
    password: str = Field(min_length=8, max_length=72)
    display_name: str = Field(default="", max_length=40)

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        try:
            return normalize_phone(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        return validate_password(value)

    @field_validator("display_name")
    @classmethod
    def _name(cls, value: str) -> str:
        return sanitize_text(value, 40) if value else ""


class LoginRequest(StrictModel):
    phone: str = Field(min_length=10, max_length=20)
    password: str = Field(min_length=1, max_length=72)

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        try:
            return normalize_phone(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc


class ProfileUpdate(StrictModel):
    display_name: str = Field(min_length=1, max_length=40)

    @field_validator("display_name")
    @classmethod
    def _name(cls, value: str) -> str:
        return sanitize_text(value, 40)


class ChangePasswordRequest(StrictModel):
    new_password: str = Field(min_length=6, max_length=72)
    confirm_password: str = Field(min_length=6, max_length=72)

    @model_validator(mode="after")
    def _match(self):
        if self.new_password != self.confirm_password:
            raise ValueError("Пароли не совпадают")
        return self


class PhoneVerifyRequest(StrictModel):
    verification_id: str = Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class PhoneResendRequest(StrictModel):
    verification_id: str = Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class OrderCreate(StrictModel):
    service_id: str = Field(min_length=2, max_length=32, pattern=r"^[a-z0-9_-]+$")
    bank: str = Field(min_length=2, max_length=40)
    quantity: int = Field(default=1, ge=1, le=25)

    @field_validator("bank")
    @classmethod
    def _bank(cls, value: str) -> str:
        if value not in SBP_BANK_CHOICES:
            raise ValueError("Выберите банк из списка")
        return value


class CallStartRequest(StrictModel):
    kind: str = Field(default="webrtc_demo", pattern=r"^(webrtc_demo|sip)$")
    to_number: str | None = Field(default=None, min_length=10, max_length=20)
    model: str | None = Field(default=None, max_length=64)
    opening_line: str | None = Field(default=None, max_length=400)
    voice: str | None = Field(default=None, max_length=48)
    line_no: int = Field(default=1, ge=1, le=5)
    lang: str = Field(default="ru", pattern=r"^(ru|en)$")
    ab_variant: str = Field(default="", max_length=2, pattern=r"^(|a|b)$")

    @field_validator("to_number")
    @classmethod
    def _to(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        try:
            return normalize_phone(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("opening_line")
    @classmethod
    def _opening(cls, value: str | None) -> str | None:
        if value is None or not str(value).strip():
            return None
        return sanitize_text(value, 400)

    @field_validator("model")
    @classmethod
    def _model(cls, value: str | None) -> str | None:
        from .services.model_router import AUTO_MODEL, MODEL_IDS

        if value is None or value == "" or value == AUTO_MODEL:
            return AUTO_MODEL
        if value not in MODEL_IDS:
            raise ValueError("Выберите модель из пула")
        return value

    @field_validator("voice")
    @classmethod
    def _voice(cls, value: str | None) -> str | None:
        from .services.tts import voice_allowed

        if value is None or not str(value).strip():
            return None
        token = str(value).strip()
        # catalog keys/ids + "male"/"female" + the client's speaker tokens
        # ("custom", "preset_ru_male", ...) all resolve to a real engine voice.
        if not voice_allowed(token):
            raise ValueError("Выберите голос из библиотеки AI.Voice")
        return token


class CallTurnRequest(StrictModel):
    text: str = Field(min_length=1, max_length=1000)
    lang: str = Field(default="", pattern=r"^(|ru|en)$")

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        return sanitize_text(value, 1000)


class CallEndRequest(StrictModel):
    duration_sec: int = Field(default=0, ge=0, le=7200)


class CallTagsUpdate(StrictModel):
    tags: list[str] = Field(default_factory=list, max_length=6)

    @field_validator("tags")
    @classmethod
    def _tags(cls, value: list[str]) -> list[str]:
        allowed = {"hot", "callback", "refusal"}
        clean: list[str] = []
        for item in value:
            tag = str(item or "").strip().lower()
            if tag in allowed and tag not in clean:
                clean.append(tag)
        return clean


class SupportRequest(StrictModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(
        default=None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"
    )

    @field_validator("message")
    @classmethod
    def _message(cls, value: str) -> str:
        return sanitize_text(value, 2000)


class PromptUpdate(StrictModel):
    support_prompt: str = Field(min_length=20, max_length=6000)
    call_prompt: str = Field(min_length=20, max_length=6000)

    @field_validator("support_prompt", "call_prompt")
    @classmethod
    def _prompt(cls, value: str) -> str:
        return sanitize_text(value, 6000)


class OrderReview(StrictModel):
    reason: str = Field(default="", max_length=300)

    @field_validator("reason")
    @classmethod
    def _reason(cls, value: str) -> str:
        return sanitize_text(value, 300) if value else ""


class MockupRequest(StrictModel):
    business_name: str = Field(min_length=2, max_length=60)
    niche: str = Field(default="auto", pattern=r"^(auto|beauty|dental|repair|food|b2b)$")
    accent: str = Field(default="#5E6AD2", pattern=r"^#[0-9a-fA-F]{6}$")

    @field_validator("business_name")
    @classmethod
    def _business(cls, value: str) -> str:
        return sanitize_text(value, 60)


class TtsRequest(StrictModel):
    text: str = Field(min_length=1, max_length=1200)
    voice: str | None = Field(default=None, max_length=48)
    rate: str | None = Field(default=None, max_length=12)
    pitch: str | None = Field(default=None, max_length=12)
    lang: str = Field(default="ru", pattern=r"^(ru|en)$")
    speed: float = Field(default=1.0, ge=1.0, le=1.45)
    style: str | None = Field(default=None, max_length=16, pattern=r"^(live|manager|clone)?$")
    auto_breath: bool = False

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        cleaned = " ".join(sanitize_text(value, 600).split())
        if not cleaned:
            raise ValueError("Пустой текст для озвучки")
        return cleaned

    @field_validator("voice")
    @classmethod
    def _voice(cls, value: str | None) -> str | None:
        from .services.tts import voice_allowed

        if value is None or not str(value).strip():
            return None
        token = str(value).strip()
        # "custom" is the operator's active speaker card; preset_<lang>_<gender>
        # and <lang>_<gender> address one speaker slot. Both are voiced with the
        # slot's engine voice and its saved profile, never rejected.
        if not voice_allowed(token):
            raise ValueError("Выберите голос из библиотеки AI.Voice")
        return token


class HumanizeRequest(StrictModel):
    """Dry script -> live narrator markup (pauses, stress, spoken wording)."""

    text: str = Field(min_length=1, max_length=1200)
    style: str = Field(default="live", max_length=16, pattern=r"^(live|manager|clone)$")
    lang: str = Field(default="ru", pattern=r"^(ru|en)$")
    auto_breath: bool = True
    use_llm: bool = True
    eco: bool = True
    max_tokens: int = Field(default=180, ge=60, le=1400)

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError("Пустой текст")
        # Control chars never belong in a script; newlines become pauses.
        text = "".join(ch for ch in text if ch >= " " or ch in "\n\t")
        return text[:1200]


class SpeakerStyleRequest(StrictModel):
    style: str = Field(default="live", max_length=16, pattern=r"^(live|manager|clone)$")
    lang: str = Field(default="ru", pattern=r"^(ru|en)$")


class PhoneRingRequest(StrictModel):
    """Operator → phone ring signal (the call itself is already started)."""

    number: str = Field(min_length=10, max_length=20)
    lang: str = Field(default="ru", pattern=r"^(ru|en)$")
    voice: str | None = Field(default=None, max_length=48)
    opening: str | None = Field(default=None, max_length=400)
    system_prompt: str | None = Field(default=None, max_length=6000)
    call_id: int | None = Field(default=None, ge=1)

    @field_validator("number")
    @classmethod
    def _number(cls, value: str) -> str:
        try:
            return normalize_phone(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("opening")
    @classmethod
    def _opening(cls, value: str | None) -> str | None:
        if value is None or not str(value).strip():
            return None
        return sanitize_text(value, 400)

    @field_validator("system_prompt")
    @classmethod
    def _prompt(cls, value: str | None) -> str | None:
        if value is None or not str(value).strip():
            return None
        return sanitize_text(value, 6000)


class PhoneNumberRequest(StrictModel):
    number: str = Field(min_length=10, max_length=20)

    @field_validator("number")
    @classmethod
    def _number(cls, value: str) -> str:
        try:
            return normalize_phone(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc


class PhoneTranscriptRequest(StrictModel):
    number: str = Field(min_length=10, max_length=20)
    text: str = Field(min_length=1, max_length=600)
    lang: str = Field(default="", pattern=r"^(|ru|en)$")

    @field_validator("number")
    @classmethod
    def _number(cls, value: str) -> str:
        try:
            return normalize_phone(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        cleaned = " ".join(sanitize_text(value, 600).split())
        if not cleaned:
            raise ValueError("Пустая реплика")
        return cleaned


class KnowledgeUpdate(StrictModel):
    knowledge: str = Field(default="", max_length=4000)

    @field_validator("knowledge")
    @classmethod
    def _knowledge(cls, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        return sanitize_text(text, 4000)


class ABUpdate(StrictModel):
    enabled: bool = True
    script_a: str = Field(default="", max_length=400)
    script_b: str = Field(default="", max_length=400)

    @field_validator("script_a", "script_b")
    @classmethod
    def _script(cls, value: str) -> str:
        text = str(value or "").strip()
        return sanitize_text(text, 400) if text else ""


class VipGenerateRequest(StrictModel):
    kind: str = Field(default="site", pattern=r"^(site|mockup)$")
    business_name: str = Field(min_length=2, max_length=80)
    niche: str = Field(default="b2b", pattern=r"^(auto|beauty|dental|repair|food|b2b)$")
    accent: str = Field(default="#6366F1", pattern=r"^#[0-9a-fA-F]{6}$")
    brief: str = Field(default="", max_length=2000)

    @field_validator("business_name")
    @classmethod
    def _business(cls, value: str) -> str:
        return sanitize_text(value, 80)

    @field_validator("brief")
    @classmethod
    def _brief(cls, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        return sanitize_text(text, 2000)


class UserStateUpdate(StrictModel):
    """Full cabinet state: templates, prompt, voice, language and phone numbers.

    Stored as a single JSON document in ``users.settings_json`` so a reinstall
    of the Windows app or a new browser restores everything after login.
    """

    state: dict[str, Any] = Field(default_factory=dict)
    client_updated_at: str = Field(default="", max_length=40)



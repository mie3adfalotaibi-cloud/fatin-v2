"""Values administrators change from the dashboard while the system runs.

Defaults come from the deployment settings; the database holds overrides, shared by every worker.
"""
from dataclasses import asdict, dataclass

DEFAULT_WELCOME = "أجيبك عن أنظمة المديرية ولوائحها، وأذكر لك المادة ونصها."
DEFAULT_DISCLAIMER = "يجيب فطين من الأنظمة المتوفرة لديه، والقرار الرسمي لجهتك المختصة."

LIMITS = {
    "min_cover": (0.0, 1.0), "min_semantic": (0.0, 1.0), "confident_cover": (0.0, 1.0),
}


@dataclass
class Tuning:
    min_cover: float
    min_semantic: float
    confident_cover: float
    use_llm: bool
    chat_model: str
    welcome: str = DEFAULT_WELCOME
    disclaimer: str = DEFAULT_DISCLAIMER

    @classmethod
    def from_settings(cls, cfg, overrides: dict | None = None) -> "Tuning":
        t = cls(cfg.min_cover, cfg.min_semantic, cfg.confident_cover, cfg.use_llm, cfg.chat_model)
        for k, v in ((overrides or {}).get("tuning") or {}).items():
            if hasattr(t, k):
                setattr(t, k, v)
        return t

    def as_dict(self) -> dict:
        return asdict(self)


def validate(values: dict) -> dict:
    out = {}
    for k, v in values.items():
        if k in LIMITS:
            lo, hi = LIMITS[k]
            v = float(v)
            if not lo <= v <= hi:
                raise ValueError(f"{k} يجب أن يكون بين {lo} و{hi}")
        elif k == "use_llm":
            v = bool(v)
        elif k in ("chat_model",):
            v = str(v).strip()
            if not v or len(v) > 100:
                raise ValueError("اسم نموذج غير صالح")
        elif k in ("welcome", "disclaimer"):
            v = str(v).strip()
            if not 10 <= len(v) <= 600:
                raise ValueError("النص بين 10 و600 حرف")
        else:
            raise ValueError(f"إعداد غير معروف: {k}")
        out[k] = v
    return out

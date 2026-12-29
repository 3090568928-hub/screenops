"""ScreenOps Voice Desktop Control v3 toolkit (pure Python stdlib + Win32 ctypes)."""

from .bridge_v3_client import (
    DEFAULT_BASE_URL,
    DEFAULT_EVENTS_TIMEOUT_MS,
    DEFAULT_TIMEOUT_MS,
    DEFAULT_TOKEN_FILE,
    BridgeV3Client,
    is_state_busy,
    is_state_paused,
    load_bridge_token,
    redact_secret,
)
from .instant_match import match_instant, norm
from .safety_guard import (
    ExecutionBudget,
    SafetyGuard,
    evaluate_fullscreen_or_game,
    filter_transcript,
    is_cancel_utterance,
    is_confirm_utterance,
    is_proxy_control_text,
    load_safety_policy,
    match_high_risk_verb,
)
from .voice_hud import (
    HUD_EX_STYLE,
    MA_NOACTIVATE,
    SW_HIDE,
    SW_SHOWNOACTIVATE,
    HudPoller,
    HudVisibilityController,
    derive_hud_state,
    validate_window_contract,
)

__version__ = "1.4.0"

__all__ = [
    "__version__",
    "DEFAULT_BASE_URL",
    "DEFAULT_EVENTS_TIMEOUT_MS",
    "DEFAULT_TIMEOUT_MS",
    "DEFAULT_TOKEN_FILE",
    "BridgeV3Client",
    "ExecutionBudget",
    "HUD_EX_STYLE",
    "HudPoller",
    "HudVisibilityController",
    "MA_NOACTIVATE",
    "SW_HIDE",
    "SW_SHOWNOACTIVATE",
    "SafetyGuard",
    "derive_hud_state",
    "evaluate_fullscreen_or_game",
    "filter_transcript",
    "is_cancel_utterance",
    "is_confirm_utterance",
    "is_proxy_control_text",
    "is_state_busy",
    "is_state_paused",
    "load_bridge_token",
    "load_safety_policy",
    "match_high_risk_verb",
    "match_instant",
    "norm",
    "redact_secret",
    "validate_window_contract",
]

"""Human-in-the-loop confirmation for actions that spend money.

The AI client must never be able to approve a payment on its own. Before the
final "Pay Now" click we ask the human directly, outside the AI conversation:

1. macOS: a native dialog via osascript.
2. Linux: a native dialog via zenity, if installed.
3. Otherwise: MCP elicitation, which the client shows to the user as a form.

If none of these can be shown, the action is refused. The only way to skip
this is to set BLINKIT_REQUIRE_CONFIRMATION=false in the environment, which is
a decision only the person running the server can make.
"""

import asyncio
import os
import shutil
import sys

DIALOG_TIMEOUT_SECONDS = 120
CONFIRM_LABEL = "Place order"


def confirmation_required() -> bool:
    return os.environ.get("BLINKIT_REQUIRE_CONFIRMATION", "true").lower() != "false"


async def _run(args: list[str]) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        stdin=asyncio.subprocess.DEVNULL,
    )
    out, _ = await proc.communicate()
    return proc.returncode, out.decode(errors="replace")


async def _macos_dialog(summary: str) -> bool | None:
    if sys.platform != "darwin" or not shutil.which("osascript"):
        return None
    # The summary is passed as an argv item, never interpolated into the
    # AppleScript source, so page text cannot inject script.
    script = [
        "on run argv",
        "display dialog (item 1 of argv) with title \"Blinkit MCP: confirm payment\" "
        f"buttons {{\"Cancel\", \"{CONFIRM_LABEL}\"}} default button \"Cancel\" "
        f"cancel button \"Cancel\" with icon caution giving up after {DIALOG_TIMEOUT_SECONDS}",
        "end run",
    ]
    args = ["osascript"]
    for line in script:
        args += ["-e", line]
    args += ["--", summary]
    code, out = await _run(args)
    return code == 0 and f"button returned:{CONFIRM_LABEL}" in out and "gave up:true" not in out


async def _zenity_dialog(summary: str) -> bool | None:
    if not sys.platform.startswith("linux") or not shutil.which("zenity"):
        return None
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    code, _ = await _run([
        "zenity", "--question", "--no-markup",
        "--title=Blinkit MCP: confirm payment",
        f"--ok-label={CONFIRM_LABEL}", "--cancel-label=Cancel",
        f"--timeout={DIALOG_TIMEOUT_SECONDS}",
        f"--text={summary}",
    ])
    return code == 0


async def _elicit(summary: str, mcp_ctx) -> bool | None:
    if mcp_ctx is None:
        return None
    try:
        from pydantic import BaseModel, Field

        class PaymentConfirmation(BaseModel):
            confirm: bool = Field(
                default=False,
                description="Tick to allow this Blinkit order to be placed",
            )

        result = await mcp_ctx.elicit(
            message=summary + "\n\nTick 'confirm' and accept to place the order.",
            schema=PaymentConfirmation,
        )
    except Exception:
        return None  # client does not support elicitation
    return result.action == "accept" and bool(getattr(result.data, "confirm", False))


async def confirm_with_human(summary: str, mcp_ctx=None) -> tuple[bool, str]:
    """Returns (approved, how). `how` describes which channel answered."""
    if not confirmation_required():
        return True, "confirmation disabled by BLINKIT_REQUIRE_CONFIRMATION=false"

    for name, fn in (
        ("native macOS dialog", _macos_dialog),
        ("native Linux dialog", _zenity_dialog),
    ):
        try:
            answer = await fn(summary)
        except Exception:
            answer = None
        if answer is not None:
            return answer, name

    answer = await _elicit(summary, mcp_ctx)
    if answer is not None:
        return answer, "MCP elicitation"

    return False, "no way to ask the user directly (no native dialog, no elicitation support)"

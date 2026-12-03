from mcp.server.fastmcp import FastMCP, Image, Context
from src.auth import BlinkitAuth
from src.order.blinkit_order import BlinkitOrder
from src.utils.confirm import confirm_with_human
import io
import sys
import asyncio
from contextlib import redirect_stdout
from dotenv import load_dotenv
import os

load_dotenv()

# Initialize FastMCP
SERVE_SSE = os.environ.get("SERVE_HTTPS", "").lower() == "true"

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

if SERVE_SSE:
    # Security: the SSE server has no authentication, so anyone who can reach
    # it can drive the logged-in Blinkit account. Bind to loopback by default
    # and refuse other interfaces unless explicitly allowed.
    _host = os.environ.get("BLINKIT_HOST", "127.0.0.1")
    _port = int(os.environ.get("BLINKIT_PORT", "8000"))
    if _host not in _LOOPBACK_HOSTS and os.environ.get(
        "BLINKIT_ALLOW_REMOTE", ""
    ).lower() != "true":
        sys.exit(
            f"Refusing to serve on {_host}: the SSE server has no authentication. "
            "Set BLINKIT_ALLOW_REMOTE=true only if you understand the risk."
        )
    print(f"Serving SSE on {_host}:{_port}", file=sys.stderr)
    mcp = FastMCP("blinkit-mcp", host=_host, port=_port)
else:
    # stdout is the JSON-RPC channel in stdio mode; never print to it here.
    mcp = FastMCP("blinkit-mcp")

_DATA_DIR = os.path.expanduser("~/.blinkit_mcp")

# Marker files for background Playwright install status
_INSTALL_MARKER = os.path.expanduser("~/.blinkit_mcp/.playwright_installing")
_INSTALL_DONE_MARKER = os.path.expanduser("~/.blinkit_mcp/.playwright_ready")


def _is_playwright_installing() -> bool:
    """Check if the background Playwright install is still running."""
    return os.path.exists(_INSTALL_MARKER)


async def _wait_for_playwright_install(timeout: float = 120.0) -> bool:
    """Wait for the background Playwright install to finish. Returns True if ready."""
    if not _is_playwright_installing():
        return True

    print("Playwright browser is being installed in the background. Waiting...")
    elapsed = 0.0
    while _is_playwright_installing() and elapsed < timeout:
        await asyncio.sleep(1.0)
        elapsed += 1.0

    if _is_playwright_installing():
        print(f"Playwright install still running after {timeout}s.")
        return False

    print("Playwright browser install finished.")
    return True


# Global Context to maintain session
class BlinkitContext:
    def __init__(self):
        # Explicitly use the shared session path
        import os

        session_path = os.path.expanduser("~/.blinkit_mcp/cookies/auth.json")
        headless = os.environ.get("HEADLESS", "true").lower() == "true"
        self.auth = BlinkitAuth(headless=headless, session_path=session_path)
        self.order = None
        # Last cart snapshot, shown to the human in the payment confirmation.
        self.last_cart = None

    async def ensure_started(self):
        # If Playwright browser is being installed in the background, wait for it
        if _is_playwright_installing():
            ready = await _wait_for_playwright_install(timeout=120.0)
            if not ready:
                raise RuntimeError(
                    "Playwright Firefox browser is still being downloaded. "
                    "Please wait a moment and try again."
                )

        # Check if browser/page is active. If page is closed, restart.
        restart = False
        if not self.auth.page:
            restart = True
        else:
            try:
                # Check if page is still connected
                if self.auth.page.is_closed():
                    restart = True
                else:
                    # Optional: Check browser context too
                    pass
            except Exception:
                restart = True

        if restart:
            print("Browser not active or closed. Launching...")
            try:
                await self.auth.start_browser()
            except Exception as e:
                error_msg = str(e)
                if "Executable doesn't exist" in error_msg:
                    # Playwright browser binary is missing — may still be installing
                    if _is_playwright_installing():
                        raise RuntimeError(
                            "Playwright Firefox is still being downloaded in the background. "
                            "Please wait a moment and try again."
                        )
                    else:
                        raise RuntimeError(
                            "Playwright Firefox browser is not installed. "
                            "Please run: playwright install firefox"
                        )
                raise
            self.order = BlinkitOrder(self.auth.page)
        elif self.order is None and self.auth.page:
            # Browser is active but order object missing (e.g. from partial failure or manual restart)
            self.order = BlinkitOrder(self.auth.page)


ctx = BlinkitContext()


@mcp.tool()
async def check_login() -> str:
    """Check if the current session is logged in. Returns 'Logged In' or 'Not Logged In'."""
    await ctx.ensure_started()
    if await ctx.auth.is_logged_in():
        # Refresh session file
        await ctx.auth.save_session()
        return "Logged In"
    return "Not Logged In"


@mcp.tool()
async def set_location(location_name: str) -> str:
    """Manually set the delivery location via search. Pass 'detect' to click 'Detect my location'. The flow should be: login -> set_location('detect') -> add items -> check_cart -> if address not same, use get_addresses and select_address. Do not use this tool to fix address after adding items."""
    await ctx.ensure_started()
    await ctx.order.set_location(location_name)
    return f"Location search initiated for {location_name}. Please check result."


@mcp.tool()
async def login(phone_number: str) -> str:
    """Log in to Blinkit. Returns status or prompts for OTP (which will be sent to your phone)."""
    await ctx.ensure_started()

    # Check session first
    if await ctx.auth.is_logged_in():
        return "Already logged in with valid session."

    f = io.StringIO()
    with redirect_stdout(f):
        await ctx.auth.login(phone_number)
    return f.getvalue()


@mcp.tool()
async def enter_otp(otp: str) -> str:
    """Enter the OTP received on your phone to complete authentication."""
    await ctx.ensure_started()
    f = io.StringIO()
    with redirect_stdout(f):
        await ctx.auth.enter_otp(otp)
        if await ctx.auth.is_logged_in():
            await ctx.auth.save_session()
            print("Session saved successfully.")
        else:
            print("Login verification might have failed or is still processing.")
    return f.getvalue()


@mcp.tool()
async def search(query: str) -> str:
    """Search for a product on Blinkit. Returns a list of items with their IDs."""
    await ctx.ensure_started()
    f = io.StringIO()
    with redirect_stdout(f):
        await ctx.order.search_product(query)
        results = await ctx.order.get_search_results()
        if results:
            print(f"\nFound {len(results)} results:")
            for item in results:
                print(
                    f"[{item['index']}] ID: {item['id']} | {item['name']} - {item['price']}"
                )
        else:
            print("No results found.")
    return f.getvalue()


@mcp.tool()
async def add_to_cart(item_id: str, quantity: int = 1) -> str:
    """Add an item to the cart. Optional: specify quantity (default 1)."""
    await ctx.ensure_started()
    f = io.StringIO()
    with redirect_stdout(f):
        await ctx.order.add_to_cart(item_id, quantity)
    return f.getvalue()


@mcp.tool()
async def remove_from_cart(item_id: str, quantity: int = 1) -> str:
    """Remove a specific quantity of an item from the cart."""
    await ctx.ensure_started()
    f = io.StringIO()
    with redirect_stdout(f):
        await ctx.order.remove_from_cart(item_id, quantity)
    return f.getvalue()


@mcp.tool()
async def check_cart() -> str:
    """Check the current cart products, total value, and the delivery address. If the delivery address is not the intended one, use get_addresses and select_address to change it."""
    await ctx.ensure_started()
    f = io.StringIO()
    with redirect_stdout(f):
        content = await ctx.order.get_cart_items()
    ctx.last_cart = str(content)

    return f.getvalue() + "\nCart Details:\n" + str(content)


@mcp.tool()
async def checkout() -> str:
    """Proceed to checkout (clicks Proceed / Pay button). DO NOT call this if you need to change the delivery address. To change address, use get_addresses and select_address BEFORE checkout! Do not use set_location to fix address here."""
    await ctx.ensure_started()
    f = io.StringIO()
    with redirect_stdout(f):
        await ctx.order.place_order()
    return f.getvalue()


@mcp.tool()
async def get_addresses() -> str:
    """Get the list of saved addresses. Use this and select_address to change address on the cart page, if the address in check_cart is incorrect."""
    await ctx.ensure_started()
    addresses = await ctx.order.get_saved_addresses()
    if not addresses:
        return (
            "No addresses found or Address Modal is not open. Try to open kart first."
        )

    out = "Saved Addresses:\n"
    for addr in addresses:
        out += f"[{addr['index']}] {addr['label']} - {addr['details']}\n"
    return out


@mcp.tool()
async def select_address(index: int) -> str:
    """Select a delivery address by its index. Only use this BEFORE checkout."""
    await ctx.ensure_started()
    f = io.StringIO()
    with redirect_stdout(f):
        await ctx.order.select_address(index)
    return f.getvalue()


@mcp.tool()
async def proceed_to_pay() -> str:
    """Proceed to payment (clicks Proceed button again). Use after selecting address."""
    await ctx.ensure_started()
    f = io.StringIO()
    with redirect_stdout(f):
        await ctx.order.place_order()
    return f.getvalue()


@mcp.tool()
async def select_payment_method():
    """Select the payment method: opens UPI and generates a QR code for the user to scan. Cash on Delivery is never chosen unless the user has set BLINKIT_ALLOW_COD=true."""
    await ctx.ensure_started()
    f = io.StringIO()
    with redirect_stdout(f):
        res = await ctx.order.select_payment_method()
        if isinstance(res, dict):
            status = res.get("status", "")
            print(status)
            import base64
            import os
            import sys
            import subprocess

            b64_data = res.get("qr_base64")
            img_format = res.get("format", "png")

            # Save the image in the private data folder (not the current
            # working directory) and open it for the user.
            if img_format not in ("png", "jpeg", "jpg", "gif", "webp"):
                img_format = "png"
            os.makedirs(_DATA_DIR, mode=0o700, exist_ok=True)
            qr_path = os.path.join(_DATA_DIR, f"payment_qr.{img_format}")
            try:
                fd = os.open(qr_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as f_img:
                    f_img.write(base64.b64decode(b64_data))

                # Automatically open the image
                if sys.platform == "darwin":
                    subprocess.run(["open", qr_path])
                elif sys.platform.startswith("linux"):
                    subprocess.run(["xdg-open", qr_path])
                elif sys.platform == "win32":
                    os.startfile(qr_path)
            except Exception as e:
                print(f"Failed to save/open QR code image: {e}")

            img = Image(
                data=base64.b64decode(b64_data),
                format=img_format,
            )

            instruction = f"\n\n[INSTRUCTION TO AI: The QR Code has been saved to '{qr_path}' and automatically opened on the user's screen. Tell the user to check the newly opened image window to scan the QR code and complete their payment. DO NOT try to render the image in your response via markdown.]\n"
            return [f.getvalue() + instruction, img]
        elif res:
            print(res)
    return f.getvalue()


def _payment_summary() -> str:
    cart = ctx.last_cart or "(cart was not checked in this session; open Blinkit to review it)"
    if len(cart) > 1500:
        cart = cart[:1500] + "\n..."
    return (
        "An AI assistant is about to place a Blinkit order on your account.\n"
        "If Cash on Delivery was selected, the order is placed immediately.\n\n"
        + cart
    )


@mcp.tool()
async def pay_now(mcp_ctx: Context) -> str:
    """Click the 'Pay Now' button to complete the transaction. The user is asked
    to approve the order directly (native dialog or client prompt) before the
    click; the AI cannot approve it. Call check_cart first so the user sees the
    items and total in that prompt."""
    await ctx.ensure_started()

    approved, how = await confirm_with_human(_payment_summary(), mcp_ctx)
    if not approved:
        return (
            f"Payment NOT placed: the user did not approve it ({how}). "
            "Do not retry unless the user asks you to."
        )

    f = io.StringIO()
    with redirect_stdout(f):
        print(f"User approved the payment via {how}.")
        await ctx.order.click_pay_now()
    return f.getvalue()


@mcp.tool()
async def logout() -> str:
    """Delete the saved Blinkit session from this computer and close the browser."""
    removed = ctx.auth.delete_session()
    try:
        await ctx.auth.close()
    except Exception:
        pass
    ctx.auth.page = None
    ctx.order = None
    ctx.last_cart = None
    return "Saved session deleted." if removed else "No saved session was found."


@mcp.tool()
async def get_order_history(count: int = 10) -> str:
    """Fetch recent Blinkit order history in an LLM-friendly format: for each
    order, its date, total, status, and the items bought (name, variant,
    quantity, price). Use this to see what the user has ordered before and infer
    recurring purchases when building an order. `count` sets how many recent
    orders to fetch (default 10)."""
    await ctx.ensure_started()
    return await ctx.order.get_order_history(count)

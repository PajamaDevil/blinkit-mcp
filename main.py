import builtins
import sys
import time

# In stdio mode, stdout is the JSON-RPC channel to Claude Desktop. Any plain
# print() that is not captured by a tool's redirect_stdout would corrupt it
# (and never reaches the log). Send those to stderr, which Claude Desktop
# writes to ~/Library/Logs/Claude/mcp-server-blinkit.log, with a timestamp.
_REAL_STDOUT = sys.stdout
_builtin_print = builtins.print


def _safe_print(*args, file=None, **kwargs):
    if file is None:
        if sys.stdout is _REAL_STDOUT:
            file = sys.stderr
            args = (time.strftime("[blinkit %H:%M:%S]"),) + args
        else:
            file = sys.stdout  # captured by a tool's redirect_stdout
    _builtin_print(*args, file=file, **kwargs)


builtins.print = _safe_print

from src.server import mcp, SERVE_SSE  # noqa: E402


def main():
    # Run the MCP server
    if SERVE_SSE:
        mcp.run(transport="sse")
    else:
        mcp.run()


if __name__ == "__main__":
    main()

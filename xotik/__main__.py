# Import userbot, bot client, bot token, and API credentials
from clients import xotik, xotik_bot, token

# Import PyTgCalls class for voice chat handling
from pytgcalls import PyTgCalls

# Import glob to load plugin files dynamically
from glob import glob

# Import asyncio utilities for async execution
from asyncio import sleep, run, get_event_loop, create_task

# Import signal handling utilities
from signal import signal, SIGINT

# Import path utilities
from os.path import abspath, join, dirname

# Import system module for path manipulation
from sys import path

# Import Path class for file path handling
from pathlib import Path

# Import importlib for dynamic module loading
from importlib import import_module

# Import devnull to suppress unwanted output
from os import devnull

# Import redirect_stdout to redirect print output
from contextlib import redirect_stdout

# Import stream handler initializer
from managers import init_stream_handler

# Import the current version of Xotik
from __version__ import __version__

# Import function to retrieve the current Python interpreter version
from platform import python_version

# Import the Telethon library to get its version
from telethon import version

# Import PyTgCalls library version
from pytgcalls import __version__ as pytgcalls_version

# Import SessionGuard (local-only monitoring, no joins, no logout)
from core import SessionGuard

# Get project root and package directory paths
base_dir = abspath(join(dirname(__file__), ".."))
package_dir = abspath(dirname(__file__))

# Add project root and package directory to system path
path.insert(0, base_dir)
path.insert(0, package_dir)

# Voice engine handles (None until a user session exists)
ghost = None
shadow = None

# Chats the account joined for the active relay (used by /relaystop)
relay_source = None
relay_target = None

# Async loading animation with spinner
async def loading(text, duration=2):
    # Spinner frames for animation
    frames = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]

    # Calculate end time for animation
    end = get_event_loop().time() + duration

    # Initialize frame counter
    loading = 0

    # Loop until duration ends
    while get_event_loop().time() < end:
        # Print animated loading frame
        print(f"\r{frames[loading % len(frames)]} {text}", end="")

        # Wait briefly before next frame
        await sleep(0.1)

        # Increment frame index
        loading += 1

    # Print completion message
    print(f"\r✔️ {text}")

# Define graceful shutdown handler
def signal_handler(sig, frame):
    # Print received signal
    print("\nReceived signal:", sig)

    # Notify shutdown process
    print("Stopping Xotik gracefully...")

    # Disconnect userbot client if it exists
    if xotik:
        xotik.disconnect()

    # Disconnect bot client
    xotik_bot.disconnect()

    # Exit the program
    exit(0)

# Register SIGINT (Ctrl+C) signal handler
signal(SIGINT, signal_handler)

# Async function to load plugins
async def load_plugins():
    # Iterate through all plugin files
    for plugin_path in glob("xotik/plugins/**/*.py", recursive=True):

        # Skip __init__.py files
        if plugin_path.endswith("__init__.py"):
            continue

        # Convert path to Path object
        plugin_path = Path(plugin_path)

        # Convert file path to module path
        module_path = ".".join(plugin_path.with_suffix("").parts)

        # Dynamically import the plugin module
        import_module(module_path)

# Main async function
async def main():
    # Show loading animation for plugins
    await loading("Loading plugins...", 1)

    # Load all plugins before starting
    await load_plugins()

    try:
        # Declare global PyTgCalls instances
        global ghost, shadow

        # Show loading animation for Xotik startup
        await loading("Starting Xotik...", 1.5)

        # Start the bot client (this is the control surface)
        await xotik_bot.start(bot_token=token)

        # Show loading animation for user account startup
        await loading("Starting Assistant Bot...", 1)

        if xotik:
            # Start the user account from the locally stored session
            await xotik.start()

            # Show loading animation for voice engine initialization
            await loading("Initializing Voice Engine...", 1)

            # Initialize PyTgCalls instances
            ghost = PyTgCalls(xotik)
            shadow = PyTgCalls(xotik)

            # Hide PyTgCalls logs
            with open(devnull, "w") as f, redirect_stdout(f):
                # Start ghost client
                await ghost.start()

                # Start shadow client
                await shadow.start()

            # Initialize stream handler for ghost
            init_stream_handler(ghost)

            # Session monitoring runs locally only (no third-party report
            # group, no joins, no remote alerting, no forced logout).
            guard = SessionGuard(xotik, max_sessions=25)
            create_task(guard.monitor())
        else:
            # No session stored yet: tell the owner what to do
            print(
                "No user session found.\n"
                "Open the bot in Telegram and send /login to create one, "
                "then restart the bot (uv run xotik)."
            )

        # Read the git commit the running code came from, so it is visible
        # in the banner whether the latest pull is actually loaded
        def get_build():
            try:
                git_dir = Path(dirname(dirname(abspath(__file__)))) / ".git"
                head = (git_dir / "HEAD").read_text().strip()
                if head.startswith("ref: "):
                    ref = head[5:]
                    ref_file = git_dir / ref
                    if ref_file.exists():
                        return ref_file.read_text().strip()[:7]
                    packed = (git_dir / "packed-refs").read_text()
                    for line in packed.splitlines():
                        if line.endswith(" " + ref):
                            return line.split()[0][:7]
                return head[:7]
            except Exception:
                return "unknown"

        # Function to retrieve version details
        def get_versions():
            # Return dictionary of component versions
            return {
                "Xotik": __version__,
                "Build": get_build(),
                "Python": python_version(),
                "Telethon": version.__version__,
                "PyTgCalls": pytgcalls_version,
            }

        # Function to display ASCII banner with versions
        def show_banner():
            # Get version details
            versions = get_versions()

            # Print formatted banner with version info
            print(f"""
         ▄       ▄
        ▄ ▀▄   ▄▀ ▄     Xotik: {versions['Xotik']}
        █▄█▀███▀█▄█     Python: {versions['Python']}
        ▀█████████▀     Telethon: {versions['Telethon']}
         ▄▀     ▀▄      PyTgCalls: {versions['PyTgCalls']}
                         Build: {versions['Build']}
        ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        All jutsu systems await your command
        ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        """)

        # Call function to display banner
        show_banner()

        # Keep the program running indefinitely
        await sleep(float("inf"))

    except KeyboardInterrupt:
        # Handle manual interruption
        print("\nKeyboardInterrupt received. Stopping Xotik gracefully...")

        # Disconnect userbot client if it exists
        if xotik:
            await xotik.disconnect()

        # Disconnect bot client
        await xotik_bot.disconnect()

# Run event loop
run(main())

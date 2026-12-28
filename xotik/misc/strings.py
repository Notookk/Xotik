# Import the current version of Xotik
from __version__ import __version__

# Import the Telethon library to get its version
from telethon import version

# Import PyTgCalls library version
from pytgcalls import __version__ as pytgcalls_version

# Import function to retrieve the current Python interpreter version
from platform import python_version

# Generate alive status message
def get_alive_text(first_name):
    # Construct the alive message content
    alive_text = (
        f"Hello {first_name},\nFully operational, ever alert, and ready to assist you. "
        "Crafted with code and powered by logic, I watch the stream of commands with unwavering focus.\n\n"
        f"Xotik: {__version__}\n"
        f"Python: {python_version()}\n"
        f"Telethon: {version.__version__}\n"
        f"PyTgCalls: {pytgcalls_version}\n\n"
        "Thank you"
    )

    # Return the alive message
    return alive_text

# Generate Jutsu menu text
def jutsu_menu_text():
    # Construct the menu text content
    jutsu_text = (
        f"Xotik\nVersion: {__version__}\nCategory: Jutsu\n\n"
        "The usage of all features in the Jutsu category is documented here."
    )

    # Return the menu text
    return jutsu_text

# Generate Default menu text
def default_menu_text():
    # Construct the menu text content
    default_text = (
        f"Xotik\nVersion: {__version__}\nCategory: Default\n\n"
        "The usage of all features in the Default category is documented here."
    )

    # Return the menu text
    return default_text

# Generate system menu text
def system_menu_text():
    # Construct system menu description
    system_text = (
        f"Xotik\nVersion: {__version__}\nCategory: System\n\n"
        "The usage of all features in the System category is documented here."
    )

    # Return the system menu text
    return system_text
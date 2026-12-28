# Import Button class for creating inline buttons
from telethon.tl.custom import Button

# Main categories menu buttons
categories_menu = [
    [
        Button.inline("🔊 Voice Tools", b'jutsu'),
        Button.inline("ℹ️ General", b'default'),
        Button.inline("⚙️ System", b'system')
    ]
]

# Voice Tools menu buttons (button data keys stay unchanged, only labels rename)
jutsu_menu = [
    [
        Button.inline("Audio Boost", b'rasengan'),
        Button.inline("Loop Mute", b'genjutsu')
    ],
    [
        Button.inline("VC Loop", b'noroi'),
        Button.inline("VC Server IP", b'byakugan')
    ],
    [
        Button.inline("Live Relay", b'shadow_clone')
    ],
    [
        Button.inline("Main Menu", b'main_menu')
    ]
]

# Button to return to the Voice Tools menu
return_to_the_jutsu_menu = [
    [
        Button.inline("Back", b'back_to_the_jutsu')
    ]
]

# Default menu buttons
default_menu = [
    [   
        Button.inline("Alive", b'alive'),
        Button.inline("Ping", b'ping')
    ],
    [
        Button.inline("Main Menu", b'main_menu')
    ]
]

# Button to return to the default menu
return_to_the_default_menu = [
    [
        Button.inline("Back", b'back_to_the_default')
    ]
]

# System menu buttons
system_menu = [
    [   
        Button.inline("Install", b'install'),
        Button.inline("Uninstall", b'uninstall')
    ],
    [
        Button.inline("Login", b'login')
    ],
    [
        Button.inline("Main Menu", b'main_menu')
    ]
]

# Button to return to the system menu
return_to_the_system_menu = [
    [
        Button.inline("Back", b'back_to_the_system')
    ]
]

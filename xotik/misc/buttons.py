# Import Button class for creating inline buttons
from telethon.tl.custom import Button

# Main categories menu buttons
categories_menu = [
    [
        Button.inline("🪄 Jutsu", b'jutsu'),
        Button.inline("🧩 Default", b'default'),
        Button.inline("🤖 System", b'system')
    ]
]

# Jutsu menu buttons
jutsu_menu = [
    [
        Button.inline("Rasengan", b'rasengan'),
        Button.inline("Genjutsu", b'genjutsu')
    ],
    [
        Button.inline("Noroi", b'noroi'),
        Button.inline("Byakugan", b'byakugan')
    ],
    [
        Button.inline("Shadow Clone", b'shadow_clone')
    ],
    [
        Button.inline("Main Menu", b'main_menu')
    ]
]

# Button to return to the jutsu menu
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

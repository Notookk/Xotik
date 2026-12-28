# Import the xotik_bot client instance
from clients import xotik_bot

# Import environment variable
from os import environ

# Import event handling utilities from Telethon
from telethon import events

# Import various menu layouts and utility functions from the misc
from misc import categories_menu, jutsu_menu, jutsu_menu_text, return_to_the_jutsu_menu, default_menu, default_menu_text, return_to_the_default_menu, system_menu, system_menu_text, return_to_the_system_menu

# Import the current version
from __version__ import __version__

# Import functions from os.path to work with file and directory paths
from os.path import dirname, join, abspath

# Get the owner's user ID from environment variables and convert it to integer
owner = int(environ["owner"])

# Register a callback query event handler for the Xotik bot
@xotik_bot.on(events.CallbackQuery)
async def query_response(event):
    try:
        # Get the user ID of the person who triggered the callback
        user_id = event.original_update.user_id

        # Get the data from the button that was pressed
        button_data = event.data

        # Check if the user is the owner of the bot
        if user_id == owner:
            # If the "Jutsu" button was pressed
            if button_data == b'jutsu':
                menu_info = jutsu_menu_text()
                await event.edit(menu_info, buttons=jutsu_menu)
            
            # If the "Default" button was pressed
            elif button_data == b'default':
                menu_info =  default_menu_text()
                await event.edit(menu_info, buttons=default_menu)

            # If the "System" button was pressed
            elif button_data == b'system':
                menu_info =  system_menu_text()
                await event.edit(menu_info, buttons=system_menu)
            
            # If the "Rasengan" button was pressed
            elif button_data == b'rasengan':
                current_dir = dirname(__file__)
                rasengan_md_path = join(current_dir, '..', '..', 'docs', 'rasengan.md')
                rasengan_md_path = abspath(rasengan_md_path)
                with open(rasengan_md_path, 'r') as file:
                    usage = file.read()
                await event.edit(usage, buttons=return_to_the_jutsu_menu, parse_mode="markdown")
            
            # If the "Genjutsu" button was pressed
            elif button_data == b'genjutsu':
                current_dir = dirname(__file__)
                genjutsu_md_path = join(current_dir, '..', '..', 'docs', 'genjutsu.md')
                genjutsu_md_path = abspath(genjutsu_md_path)
                with open(genjutsu_md_path, 'r') as file:
                    usage = file.read()
                await event.edit(usage, buttons=return_to_the_jutsu_menu, parse_mode="markdown")
            
            # If the "Noroi" button was pressed
            elif button_data == b'noroi':
                current_dir = dirname(__file__)
                noroi_md_path = join(current_dir, '..', '..', 'docs', 'noroi.md')
                noroi_md_path = abspath(noroi_md_path)
                with open(noroi_md_path, 'r') as file:
                    usage = file.read()
                await event.edit(usage, buttons=return_to_the_jutsu_menu, parse_mode="markdown")
            
            # If the "Byakugan" button was pressed
            elif button_data == b'byakugan':
                current_dir = dirname(__file__)
                byakugan_md_path = join(current_dir, '..', '..', 'docs', 'byakugan.md')
                byakugan_md_path = abspath(byakugan_md_path)
                with open(byakugan_md_path, 'r') as file:
                    usage = file.read()
                await event.edit(usage, buttons=return_to_the_jutsu_menu, parse_mode="markdown")
            
            # If the "Shadow Clone" button was pressed
            elif button_data == b'shadow_clone':
                current_dir = dirname(__file__)
                shadow_clone_md_path = join(current_dir, '..', '..', 'docs', 'shadow_clone.md')
                shadow_clone_md_path = abspath(shadow_clone_md_path)
                with open(shadow_clone_md_path, 'r') as file:
                    usage = file.read()
                await event.edit(usage, buttons=return_to_the_jutsu_menu, parse_mode="markdown")
            
            # If the "Back(Jutsu)" button was pressed
            elif button_data == b'back_to_the_jutsu':
                menu_info =  jutsu_menu_text()
                await event.edit(menu_info, buttons=jutsu_menu)
            
            # If the "Alive" button was pressed
            elif button_data == b'alive':
                current_dir = dirname(__file__)
                alive_md_path = join(current_dir, '..', '..', 'docs', 'alive.md')
                alive_md_path = abspath(alive_md_path)
                with open(alive_md_path, 'r') as file:
                    usage = file.read()
                await event.edit(usage, buttons=return_to_the_default_menu, parse_mode="markdown")
            
            # If the "Ping" button was pressed
            elif button_data == b'ping':
                current_dir = dirname(__file__)
                ping_md_path = join(current_dir, '..', '..', 'docs', 'ping.md')
                ping_md_path = abspath(ping_md_path)
                with open(ping_md_path, 'r') as file:
                    usage = file.read()
                await event.edit(usage, buttons=return_to_the_default_menu, parse_mode="markdown")
            
            # If the "Back(Default)" button was pressed
            elif button_data == b'back_to_the_default':
                menu_info =  default_menu_text()
                await event.edit(menu_info, buttons=default_menu)
            
            # If the "Install" button was pressed
            elif button_data == b'install':
                current_dir = dirname(__file__)
                install_md_path = join(current_dir, '..', '..', 'docs', 'install.md')
                install_md_path = abspath(install_md_path)
                with open(install_md_path, 'r') as file:
                    usage = file.read()
                await event.edit(usage, buttons=return_to_the_system_menu, parse_mode="markdown")
            
            # If the "Uninstall" button was pressed
            elif button_data == b'uninstall':
                current_dir = dirname(__file__)
                uninstall_md_path = join(current_dir, '..', '..', 'docs', 'uninstall.md')
                uninstall_md_path = abspath(uninstall_md_path)
                with open(uninstall_md_path, 'r') as file:
                    usage = file.read()
                await event.edit(usage, buttons=return_to_the_system_menu, parse_mode="markdown")
            
            # If the "Back(System)" button was pressed
            elif button_data == b'back_to_the_system':
                menu_info =  system_menu_text()
                await event.edit(menu_info, buttons=system_menu)

            # If the "Login" button was pressed
            elif button_data == b'login':
                current_dir = dirname(__file__)
                login_md_path = join(current_dir, '..', '..', 'docs', 'login.md')
                login_md_path = abspath(login_md_path)
                with open(login_md_path, 'r') as file:
                    usage = file.read()
                await event.edit(usage, buttons=return_to_the_system_menu, parse_mode="markdown")
            
            # If the "Main Menu" button was pressed
            elif button_data == b'main_menu':
                await event.edit(f"Xotik\nVersion: {__version__}\n\nXotik's user manual is comprehensive, and the usage of all features is thoroughly documented here.", buttons=categories_menu)
        else:
            # Notify non-owner users that they are not authorized
            await event.answer("You do not have permission to access this resource. To proceed, you need to deploy your own Xotik.", alert=True)
            
    # Silently ignore any unexpected errors
    except:
        pass

# Import both clients: the user account client and the bot client
from clients import xotik, xotik_bot

# Import environment variable handling from the OS module
from os import environ

# Import Telethon's event handler for new outgoing messages
from telethon import events

# Define a custom class to act as a decorator for userbot commands
class Userbot:
    def __init__(self, client):
        # Store the provided client (Telethon client) for later use
        self.client = client

    # Make the class instance callable like a decorator
    def __call__(self, pattern):
        # This method will be used as a decorator for functions
        def decorator(func):
            # Register the function to handle outgoing messages matching the pattern
            @self.client.on(events.NewMessage(outgoing=True, pattern=pattern))
            async def wrapper(event):
                # Call the original function with the event
                await func(event)
            return wrapper
        return decorator

# Define a class called Watcher to act as a decorator wrapper
class Watcher:
    # Constructor method to initialize the class with a Telethon client
    def __init__(self, client):
        self.client = client

    # Make the class instance callable like a decorator
    def __call__(self):
        # Inner decorator function that takes the target function
        def decorator(func):
            # Register the function as a handler for all new incoming messages
            @self.client.on(events.NewMessage())
            async def wrapper(event):
                # Call the original function with the event object
                await func(event)
            
            # Return the wrapped handler function
            return wrapper
        
        # Return the decorator itself
        return decorator

# The owner's Telegram user ID (only this user may command the bot)
owner = int(environ["owner"])

# Create an instance of Userbot using the xotik (user account) client
Xotik = Userbot(xotik)

# Define a decorator for BOT commands: incoming messages sent to the bot by
# the owner. This is how a hosted bot is controlled.
class BotCMD:
    def __init__(self, client):
        # Store the bot client
        self.client = client

    # Make the class instance callable like a decorator
    def __call__(self, pattern):
        def decorator(func):
            # Register the function to handle incoming bot messages from the owner
            @self.client.on(events.NewMessage(incoming=True, pattern=pattern, from_users=owner))
            async def wrapper(event):
                # Call the original function with the event
                await func(event)
            return wrapper
        return decorator

# Create the bot command decorator instance (owner-gated)
XotikBot = BotCMD(xotik_bot)

# Create an instance of the Watcher decorator for all incoming messages
XotikEye = Watcher(xotik)
